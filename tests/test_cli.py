from __future__ import annotations

import json
import subprocess
from pathlib import Path

from sameout.cli import main
from tests.conftest import build_warehouse


def test_query_identical_exit_0(warehouse_path: Path, tmp_path: Path) -> None:
    old = tmp_path / "old.sql"
    new = tmp_path / "new.sql"
    old.write_text("SELECT order_id, amount FROM orders\n", encoding="utf-8")
    new.write_text("SELECT order_id, amount FROM orders\n", encoding="utf-8")
    code = main(
        [
            "query",
            "--old",
            str(old),
            "--new",
            str(new),
            "--db",
            str(warehouse_path),
            "--format",
            "json",
        ]
    )
    assert code == 0


def test_query_changed_exit_1(warehouse_path: Path, tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    old = tmp_path / "old.sql"
    new = tmp_path / "new.sql"
    old.write_text("SELECT order_id FROM orders\n", encoding="utf-8")
    new.write_text("SELECT order_id FROM orders WHERE amount > 20\n", encoding="utf-8")
    code = main(
        [
            "query",
            "--old",
            str(old),
            "--new",
            str(new),
            "--db",
            str(warehouse_path),
            "--format",
            "json",
        ]
    )
    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["verdict"] == "changed"


def test_write_sql_exit_3(warehouse_path: Path, tmp_path: Path) -> None:
    old = tmp_path / "old.sql"
    new = tmp_path / "new.sql"
    old.write_text("DROP TABLE orders\n", encoding="utf-8")
    new.write_text("SELECT 1 AS x\n", encoding="utf-8")
    code = main(["query", "--old", str(old), "--new", str(new), "--db", str(warehouse_path)])
    assert code == 3


def test_help_and_version(capsys) -> None:  # type: ignore[no-untyped-def]
    assert main(["--help"]) == 0
    help_out = capsys.readouterr().out
    assert "sameout" in help_out
    assert main(["--version"]) == 0
    version_out = capsys.readouterr().out
    assert version_out.startswith("sameout ")
    assert "0.0.1" in version_out


def test_snowflake_without_extra_is_clean_error(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    old = tmp_path / "old.sql"
    new = tmp_path / "new.sql"
    old.write_text("SELECT 1 AS x\n", encoding="utf-8")
    new.write_text("SELECT 1 AS x\n", encoding="utf-8")
    code = main(
        [
            "query",
            "--old",
            str(old),
            "--new",
            str(new),
            "--adapter",
            "snowflake",
            "--dsn",
            "snowflake://u:p@acct/DB/SCH",
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "sameout[snowflake]" in captured.err
    assert "Traceback" not in captured.err
    assert "p@" not in captured.err


def test_postgres_without_extra_is_clean_error(tmp_path: Path, capsys, monkeypatch) -> None:
    import sys

    monkeypatch.setitem(sys.modules, "psycopg", None)
    old = tmp_path / "old.sql"
    new = tmp_path / "new.sql"
    old.write_text("SELECT 1 AS x\n", encoding="utf-8")
    new.write_text("SELECT 1 AS x\n", encoding="utf-8")
    code = main(
        [
            "query",
            "--old",
            str(old),
            "--new",
            str(new),
            "--db",
            "postgresql://localhost/db",
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "sameout[postgres]" in captured.err
    assert "Traceback" not in captured.err


def test_missing_file_exit_2(warehouse_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    code = main(
        ["query", "--old", "missing-old.sql", "--new", "missing-new.sql", "--db", str(warehouse_path)]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "SQL file not found" in captured.err
    assert "Traceback" not in captured.err


def test_sql_emit_snowflake_and_bigquery(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    old = tmp_path / "old.sql"
    new = tmp_path / "new.sql"
    old.write_text("SELECT order_id, amount FROM orders\n", encoding="utf-8")
    new.write_text("SELECT order_id, amount FROM orders\n", encoding="utf-8")
    for dialect in ("duckdb", "postgres", "snowflake", "bigquery"):
        code = main(["sql", "--old", str(old), "--new", str(new), "--dialect", dialect, "--key", "order_id"])
        assert code == 0
        out = capsys.readouterr().out
        assert "sameout_old" in out
        assert dialect in out


def test_check_against_git_base(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    db = repo / "warehouse.duckdb"
    build_warehouse(db)
    sql = repo / "q.sql"
    sql.write_text("SELECT order_id, amount FROM orders WHERE status = 'paid'\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "dev"], cwd=repo, check=True)
    subprocess.run(["git", "add", "q.sql"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=repo, check=True, capture_output=True)
    sql.write_text(
        "WITH paid AS (SELECT order_id, amount FROM orders WHERE status = 'paid') "
        "SELECT order_id, amount FROM paid\n",
        encoding="utf-8",
    )
    cwd = Path.cwd()
    try:
        import os

        os.chdir(repo)
        code = main(["check", "q.sql", "--base", "HEAD", "--db", str(db), "--format", "json"])
    finally:
        os.chdir(cwd)
    assert code == 0


def test_project_and_individual_comparison_policy(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    Path("old.sql").write_text("SELECT * FROM (VALUES (1, 10), (2, 20)) t(id, amount)")
    Path("new.sql").write_text("SELECT * FROM (VALUES (1, 20), (2, 10)) t(id, amount)")
    args = ["query", "--old", "old.sql", "--new", "new.sql", "--db", ":memory:", "--format", "json"]

    def compare(expected, *flags):
        assert main([*args, *flags]) == expected
        return json.loads(capsys.readouterr().out)

    assert compare(1)["verdict"] == "changed"
    Path("sameout.toml").write_text('mode = "statistical"\n')
    assert compare(0)["verdict"] == "equivalent"
    assert compare(1, "--key", "id")["verdict"] == "changed"
    assert compare(1, "--mode", "strict")["verdict"] == "changed"
    Path("new.sql").write_text("SELECT * FROM (VALUES (1, 10), (2, 21)) t(id, amount)")
    assert compare(1)["verdict"] == "changed"
    Path("personal.toml").write_text('[sameout]\nmode = "statistical"\n[checks]\nnumeric_drift = "info"\n')
    report = compare(0, "--config", "personal.toml")
    assert report["verdict"] == "equivalent"
    assert any(f["code"] == "numeric_drift" and f["severity"] == "info" for f in report["findings"])
    assert compare(1, "--config", "personal.toml", "--mode", "strict")["verdict"] == "changed"
    Path("new.sql").write_text("SELECT 1 AS renamed")
    assert compare(1, "--config", "personal.toml")["verdict"] == "changed"
    Path("new.sql").write_text("SELECT random() AS id")
    assert compare(3, "--config", "personal.toml")["verdict"] == "unverified"


def test_key_diagnostic_settings_preserve_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    Path("old.sql").write_text("SELECT * FROM (VALUES (1), (2)) t(id)")
    Path("new.sql").write_text("SELECT * FROM (VALUES (1), (1)) t(id)")
    args = ["query", "--old", "old.sql", "--new", "new.sql", "--db", ":memory:", "--key", "id", "--format", "json"]
    for hidden, visible in [("fanout", "key_groups"), ("key_groups", "fanout")]:
        Path("sameout.toml").write_text(f'[checks]\n{hidden} = "off"\n')
        assert main(args) == 1
        findings = json.loads(capsys.readouterr().out)["findings"]
        codes = {f["code"]: f["severity"] for f in findings}
        assert codes["keyed_mismatch"] == "error"
        assert codes[visible] == "info"
        assert hidden not in codes


def test_timeout_flag_overrides_config(tmp_path, monkeypatch, capsys):
    from sameout.cli import resolve

    monkeypatch.chdir(tmp_path)
    Path("old.sql").write_text("SELECT 1 AS id\n", encoding="utf-8")
    Path("new.sql").write_text("SELECT 1 AS id\n", encoding="utf-8")
    Path("sameout.toml").write_text("timeout_s = 90\n", encoding="utf-8")
    seen: dict[str, float] = {}
    real = resolve.open_adapter

    def capture(db=None, **kwargs):  # type: ignore[no-untyped-def]
        seen["timeout_s"] = kwargs["timeout_s"]
        return real(db, **kwargs)

    monkeypatch.setattr(resolve, "open_adapter", capture)
    args = ["query", "--old", "old.sql", "--new", "new.sql", "--db", ":memory:", "--format", "json"]
    assert main(args) == 0
    assert seen["timeout_s"] == 90
    assert main([*args, "--timeout", "120"]) == 0
    assert seen["timeout_s"] == 120
    capsys.readouterr()


def test_invalid_timeout_is_usage_error(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    Path("old.sql").write_text("SELECT 1 AS id\n", encoding="utf-8")
    Path("new.sql").write_text("SELECT 1 AS id\n", encoding="utf-8")
    args = ["query", "--old", "old.sql", "--new", "new.sql", "--db", ":memory:"]
    assert main([*args, "--timeout", "0"]) == 2
    assert main([*args, "--timeout", "-5"]) == 2
    err = capsys.readouterr().err
    assert "timeout" in err.lower()
    assert "Traceback" not in err


def test_comparison_help_explains_statistical_checks(capsys):
    for command in ("check", "query"):
        assert main([command, "--help"]) == 0
        help_text = capsys.readouterr().out
        for term in ("row_count", "null_rate", "nonfinite_rate", "numeric_drift", "categorical_drift",
                     "PSI", "Jensen-Shannon", "KS", "Benjamini-Hochberg"):
            assert term in help_text
