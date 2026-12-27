import json
from pathlib import Path

import pytest

from sameout.cli import main
from sameout.config.settings import Config
from sameout.engine.check import check_equivalence
from tests.test_git_check import _init_repo

ARGS = ["query", "--old", "old.sql", "--new", "new.sql", "--db", ":memory:"]


@pytest.fixture
def pair(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("old.sql").write_text("SELECT * FROM (VALUES (1,10),(2,20)) t(id,amount)")
    Path("new.sql").write_text("SELECT * FROM (VALUES (1,20),(2,10)) t(id,amount)")


@pytest.mark.parametrize("setting", ['mode = "strcit"', 'key = "missing"'])
def test_invalid_policy_fails_closed(pair, setting, capsys):
    Path("sameout.toml").write_text(setting)
    assert main(ARGS) == 2
    assert "Traceback" not in capsys.readouterr().err


def test_swap_shows_impact_even_on_pass(pair, capsys):
    assert main(ARGS) == 0
    text = capsys.readouterr().out
    assert "PASS" in text and "2 old-only" in text and "2 new-only" in text
    assert main([*ARGS, "--format", "json"]) == 0
    rows = json.loads(capsys.readouterr().out)["rows"]
    assert rows["old_only"] == rows["new_only"] == 2


def test_small_shift_passes_with_totals(adapter):
    old = "SELECT 1000+i%10 AS amount FROM range(100000) t(i)"
    new = old.replace(" AS", "+CASE WHEN i=9995 THEN 1 ELSE 0 END AS")
    result = check_equivalence(old, new, adapter, Config())
    assert result.verdict == "equivalent"
    assert result.rows.old_only == result.rows.new_only == 1
    assert result.columns[0].new_total - result.columns[0].old_total == 1


def test_ignore_drift_preserves_null_check(adapter):
    result = check_equivalence("SELECT 1 x", "SELECT NULL::INT x", adapter, Config(ignore_drift=["x"]))
    assert result.exit_code == 1
    assert any(f.code == "null_rate" and f.severity == "error" for f in result.findings)


def test_sampling_is_paired_and_filtered(pair, capsys):
    sql = "SELECT i AS id FROM range(10000) t(i)"
    Path("old.sql").write_text(sql)
    Path("new.sql").write_text(sql + " ORDER BY id DESC")
    args = [*ARGS, "--sample", "10", "--where", "id < 5000", "--format", "json"]
    counts = []
    for flag in ["--key", "--sample-by"]:
        assert main([*args, flag, "id"]) == 0
        data = json.loads(capsys.readouterr().out)
        assert data["verdict"] == "identical"
        assert data["rows"]["sample_pct"] == 10
        counts.append(data["rows"]["old_n"])
    assert 350 < counts[0] == counts[1] < 650


def test_empty_sample_is_inconclusive(pair, capsys):
    assert main([*ARGS, "--sample", "10", "--key", "id", "--where", "false"]) == 3
    assert "INCONCLUSIVE" in capsys.readouterr().out


def test_model_timeout_and_plain_output(tmp_path, monkeypatch, capsys):
    from sameout.cli import resolve

    repo, db = _init_repo(tmp_path)
    monkeypatch.chdir(repo)
    Path("sameout.toml").write_text('[models.keep]\ntimeout_s=77\npreset="tight"\n')
    Path("keep.sql").write_text("SELECT order_id, amount + 1 AS amount FROM orders")
    seen = []
    real = resolve.open_adapter

    def capture(*args, **kwargs):
        seen.append(kwargs["timeout_s"])
        return real(*args, **kwargs)

    monkeypatch.setattr(resolve, "open_adapter", capture)
    args = ["check", "keep.sql", "--base", "HEAD", "--db", str(db)]
    assert main(args) == 1
    assert seen == [77]
    assert "±0.1%" in capsys.readouterr().out
    assert main([*args, "--timeout", "90"]) == 1
    assert seen == [77, 90]


def test_inconclusive_uses_row_counts(pair, capsys):
    sql = "SELECT 10000 + i * 100 AS amount, i%2 AS flag FROM range(100) t(i)"
    Path("old.sql").write_text(sql)
    Path("new.sql").write_text(sql.replace("i%2", "1-i%2"))
    assert main(ARGS) == 3
    output = capsys.readouterr().out
    assert "100 rows" in output and "14950 rows" not in output


def test_observed_excess_is_distinct_from_weak_evidence(pair, capsys):
    Path("new.sql").write_text("SELECT * FROM (VALUES (1,10),(2,21)) t(id,amount)")
    assert main(ARGS) == 1
    output = capsys.readouterr().out
    assert "total 30 → 31 (+1)" in output
    assert "mean 15 → 15.5 (+0.5)" in output
    assert "exceeded" in output


def test_sample_scope_is_visible_in_markdown(pair, capsys):
    assert main([*ARGS, "--sample", "10"]) == 2
    assert "sample-by" in capsys.readouterr().err
    assert main([*ARGS, "--sample", "10", "--sample-by", "missing"]) == 2
    assert "missing" in capsys.readouterr().err
    sql = "SELECT i AS id FROM range(1000) t(i)"
    for path in ["old.sql", "new.sql"]:
        Path(path).write_text(sql)
    assert main([*ARGS, "--sample", "10", "--sample-by", "id", "--format", "markdown"]) == 0
    assert "Sample only — 10% of groups by id" in capsys.readouterr().out


def test_duplicate_impact_counts_copies(adapter):
    old = "SELECT * FROM (VALUES (1),(1),(1),(2)) t(id)"
    new = "SELECT * FROM (VALUES (1),(2),(3)) t(id)"
    result = check_equivalence(old, new, adapter, Config(key="id"))
    assert result.rows.old_only == 2
    assert result.rows.new_only == 1
    assert result.exit_code == 1


def test_verbose_keeps_impact_and_adds_statistics(pair, capsys):
    assert main([*ARGS, "-v"]) == 0
    out = capsys.readouterr().out
    assert "2 old-only" in out and "PSI=" in out and "mean=equivalent" in out


def test_categorical_impact_is_visible(pair, capsys):
    Path("old.sql").write_text("SELECT 'paid' AS status FROM range(100)")
    Path("new.sql").write_text("SELECT IF(i<20, 'open', 'paid') AS status FROM range(100) t(i)")
    assert main(ARGS) == 1
    assert "category share gap 20%" in capsys.readouterr().out


def test_small_nonzero_change_within_margin_is_uncertain(pair, capsys):
    Path("old.sql").write_text("SELECT * FROM (VALUES (1000),(1100),(1200)) t(amount)")
    Path("new.sql").write_text("SELECT * FROM (VALUES (1000),(1100),(1201)) t(amount)")
    assert main(ARGS) == 3
    assert "INCONCLUSIVE" in capsys.readouterr().out
