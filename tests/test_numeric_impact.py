import json
from pathlib import Path

import pytest

from sameout.cli import main
from sameout.config.settings import Config
from sameout.engine.check import check_equivalence

OLD = "SELECT * FROM (VALUES (1,10),(2,20),(3,30)) t(id,amount)"
NEW = "SELECT * FROM (VALUES (1,20),(2,10),(3,30)) t(id,amount)"


def test_swap_has_zero_transport_but_nonzero_paired_changes(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    Path("old.sql").write_text(OLD)
    Path("new.sql").write_text(NEW)
    args = ["query", "--old", "old.sql", "--new", "new.sql", "--db", ":memory:", "--key", "id"]
    assert main(args) == 1
    text = capsys.readouterr().out
    assert "2 of 3" in text and "1 increased" in text and "1 decreased" in text
    assert main([*args, "--format", "json"]) == 1
    report = json.loads(capsys.readouterr().out)
    col = report["columns"][1]
    assert col["wasserstein_1"] == 0
    assert col["paired"]["mean_delta"] == 0
    assert col["paired"]["mean_absolute_delta"] == pytest.approx(20 / 3)
    assert col["paired"]["largest_increase"] == 10
    assert col["paired"]["largest_decrease"] == -10
    assert "paired" not in report["columns"][0]


def test_continuous_percentiles_and_shift(adapter):
    result = check_equivalence(OLD, OLD.replace("SELECT *", "SELECT id, amount+5 AS amount"), adapter, Config())
    col = result.columns[1]
    assert col.wasserstein_1 == pytest.approx(5)
    assert col.quantiles["p50"].old == 20
    assert col.quantiles["p95"].old == pytest.approx(29)
    assert col.quantiles["p99"].new == pytest.approx(34.8)
    assert col.quantiles["p95"].delta == pytest.approx(5)
    assert col.paired is None


def test_unequal_sizes_and_duplicates(adapter):
    a = "SELECT * FROM (VALUES (0),(0),(6)) t(x)"
    b = "SELECT * FROM (VALUES (0),(6)) t(x)"
    for old, new in [(a, b), (b, a)]:
        assert check_equivalence(old, new, adapter).columns[0].wasserstein_1 == pytest.approx(1)


def test_composite_pairs_exclude_ambiguous_and_missing_values(adapter):
    a = "SELECT * FROM (VALUES (1,1,1.),(1,2,2.),(1,2,3.),(2,1,NULL),(3,1,9.),(NULL,1,1.)) t(a,b,x)"
    b = "SELECT * FROM (VALUES (1,1,2.),(1,2,4.),(2,1,1.),(4,1,9.),(NULL,1,2.)) t(a,b,x)"
    result = check_equivalence(a, b, adapter, Config(key=("a", "b")))
    pair = result.columns[2].paired
    assert result.verdict == "changed"
    assert pair.compared == pair.increased == 1
    assert pair.excluded_groups == 5
    assert pair.largest_decrease is None


def test_no_finite_values_have_no_distance(adapter):
    old = "SELECT 1 id, 'Infinity'::DOUBLE AS x"
    result = check_equivalence(old, "SELECT 1 id, 42::DOUBLE AS x", adapter, Config(key="id"))
    assert result.columns[1].wasserstein_1 is None
    assert result.columns[1].paired.compared == 0
    assert result.columns[1].paired.excluded_groups == 1


def test_large_integer_differences_are_preserved(adapter):
    old = "SELECT 1 id, 9007199254740992 AS amount"
    new = "SELECT 1 id, 9007199254740993 AS amount"
    col = check_equivalence(old, new, adapter, Config(key="id")).columns[1]
    assert col.wasserstein_1 == col.paired.mean_delta == 1


def test_paired_uncertainty_uses_differences(adapter):
    old = "SELECT i AS id, i*100 AS amount FROM range(1000) t(i)"
    new = old.replace("i*100", "i*100+2")
    pair = check_equivalence(old, new, adapter, Config(key="id")).columns[1].paired
    assert pair.ci_low == pair.ci_high == 2


def test_percentiles_in_markdown_and_diff(tmp_path, monkeypatch, capsys):
    from tests.test_git_check import _init_repo

    repo, db = _init_repo(tmp_path)
    monkeypatch.chdir(repo)
    Path("keep.sql").write_text("SELECT order_id, amount + 5 AS amount FROM orders")
    for command, code in [("check", 1), ("diff", 0)]:
        assert (
            main([command, "keep.sql", "--base", "HEAD", "--db", str(db), "--key", "order_id", "--format", "markdown"])
            == code
        )
        text = capsys.readouterr().out
        assert "P95" in text and "P99" in text and "Median" in text
        assert "Wasserstein" in text and "increased" in text


@pytest.mark.parametrize("dialect", ["duckdb", "postgres", "snowflake", "bigquery"])
def test_dialect_impact_sql(dialect):
    from sameout.sqlgen.compile import compile_stage3

    sql = compile_stage3(
        OLD, NEW, [("id", "int"), ("amount", "int")], dialect=dialect, edges={}, topk_values={}, key="id"
    )
    assert "mean_absolute_delta" in sql and "wasserstein_1" in sql


def test_decimal_percentiles_interpolate_between_cents(adapter):
    old = "SELECT * FROM (VALUES (1.00), (1.01)) t(x)"
    new = "SELECT * FROM (VALUES (1.01), (1.02)) t(x)"
    col = check_equivalence(old, new, adapter).columns[0]
    assert col.quantiles["p50"].old == pytest.approx(1.005)
    assert col.quantiles["p95"].new == pytest.approx(1.0195)
    assert col.quantiles["p99"].delta == pytest.approx(0.01)


def test_wasserstein_matches_synthetic_quantile_reference(adapter):
    from math import lcm
    from random import Random

    from sameout.sqlgen.compile import compile_stage3

    def query(values):
        return "SELECT * FROM (VALUES " + ",".join(f"({v})" for v in values) + ") t(x)"

    # Compare against exact transport of small synthetic equal-mass replicas.
    rng = Random(501)
    for n, m in [(1, 1), (2, 7), (15, 15), (10, 31), (39, 101)]:
        a = rng.choices(range(-20, 21), k=n)
        b = rng.choices(range(-10, 11), k=m)
        size = lcm(n, m)
        pairs = zip(sorted(a * (size // n)), sorted(b * (size // m)), strict=True)
        reference = sum(abs(x - y) for x, y in pairs) / size
        sql = compile_stage3(query(a), query(b), [("x", "int")], dialect="duckdb", edges={}, topk_values={})
        metrics = adapter.execute(sql)
        assert len(metrics) == 1
        assert float(metrics[0]["value"]) == pytest.approx(reference)
