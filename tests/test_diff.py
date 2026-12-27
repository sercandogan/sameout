"""A diff reports comparisons without enforcing the gate."""

import json
from pathlib import Path

import pytest

from sameout.cli import main
from tests.test_git_check import _git, _init_repo


@pytest.fixture
def comparison(tmp_path, monkeypatch):
    repo, db = _init_repo(tmp_path)
    monkeypatch.chdir(repo)
    Path("sameout.toml").write_text('[models.keep]\nkey = "order_id"\n')
    Path("keep.sql").write_text("SELECT order_id, amount + 1 AS amount FROM orders")
    return ["--base", "HEAD", "--db", str(db)]


def test_diff_reports_change_and_check_still_blocks(comparison, capsys):
    args = [*comparison, "--format", "json"]
    assert main(["diff", *args]) == 0
    diff = json.loads(capsys.readouterr().out)
    assert diff["path"] == "keep.sql"
    assert diff["verdict"] == "changed"
    assert diff["rows"]["old_n"] == diff["rows"]["new_n"]
    assert any(f["code"] == "keyed_mismatch" for f in diff["findings"])
    assert all(f["severity"] == "info" for f in diff["findings"])
    amount = next(c for c in diff["columns"] if c["name"] == "amount")
    assert amount["new_total"] - amount["old_total"] == diff["rows"]["old_n"]
    assert main(["check", *args]) == 1
    gate = json.loads(capsys.readouterr().out)
    assert gate["verdict"] == "changed"
    assert any(f["severity"] == "error" for f in gate["findings"])
    assert next(c for c in gate["columns"] if c["name"] == "amount")["new_total"] == amount["new_total"]


@pytest.mark.parametrize("fmt", ["text", "markdown"])
def test_diff_neutral_summary(comparison, capsys, fmt):
    assert main(["diff", "keep.sql", *comparison, "--format", fmt]) == 0
    out = capsys.readouterr().out
    assert "keep.sql" in out and "amount" in out
    assert "Total" in out or "aggregate" in out.lower()
    assert "failing checks" not in out.lower()


def test_diff_unverified_dominates_changes(comparison, capsys):
    Path("gone.sql").write_text("SELECT random() AS order_id")
    assert main(["diff", *comparison, "--format", "json"]) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["verdict"] == "unverified"
    assert {c["verdict"] for c in report["checks"]} == {"changed", "unverified"}


def test_diff_identical_empty_and_invalid(comparison, capsys):
    _git(Path.cwd(), "restore", "keep.sql")
    assert main(["diff", *comparison]) == 0
    assert "no changed" in capsys.readouterr().out
    assert main(["diff", "keep.sql", *comparison]) == 0
    out = capsys.readouterr().out
    assert "identical" in out.lower() or "PASS" in out
    assert main(["diff", "keep.sql", *comparison, "--key", "missing"]) == 2


def test_diff_does_not_pass_incomplete_diagnostics(comparison, monkeypatch):
    from sameout.adapters.duckdb import DuckDBAdapter
    from sameout.common.errors import UnverifiedError

    execute = DuckDBAdapter.execute

    def stage_one_only(self, sql):
        if "keyed_mismatches" not in sql:
            raise UnverifiedError("profile timed out")
        return execute(self, sql)

    monkeypatch.setattr(DuckDBAdapter, "execute", stage_one_only)
    assert main(["diff", *comparison]) == 3
    assert main(["check", *comparison]) == 1


def test_diff_markdown_identifies_columns_and_reports_distinct_counts(comparison, capsys):
    Path("keep.sql").write_text("SELECT order_id, amount FROM orders WHERE order_id <= 3")
    assert main(["diff", *comparison, "--format", "markdown"]) == 0
    out = capsys.readouterr().out
    assert "| numeric_drift | amount |" in out
    assert "Distinct [order_id]" in out
    assert "Total [order_id]" not in out


def test_diff_schema_and_multi_file_changes(comparison, capsys):
    Path("gone.sql").write_text("SELECT order_id, amount FROM orders")
    assert main(["diff", *comparison, "--format", "json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["verdict"] == "changed"
    checks = {c["path"]: c for c in report["checks"]}
    assert checks["gone.sql"]["schema_changes"][0]["column"] == "amount"
    assert checks["keep.sql"]["verdict"] == "changed"
