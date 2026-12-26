from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sameout.cli import main
from tests.conftest import build_warehouse


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _init_repo(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    db = repo / "warehouse.duckdb"
    build_warehouse(db)
    (repo / "keep.sql").write_text("SELECT order_id, amount FROM orders\n", encoding="utf-8")
    (repo / "gone.sql").write_text("SELECT order_id FROM orders\n", encoding="utf-8")
    (repo / "oldname.sql").write_text("SELECT status FROM orders\n", encoding="utf-8")
    _git(repo, "init")
    _git(repo, "config", "user.email", "dev@example.com")
    _git(repo, "config", "user.name", "dev")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    return repo, db


@contextmanager
def _cwd(path: Path) -> Iterator[None]:
    previous = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


def test_check_modified_sql(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    repo, db = _init_repo(tmp_path)
    (repo / "keep.sql").write_text("SELECT order_id, amount FROM orders WHERE amount > 20\n", encoding="utf-8")
    with _cwd(repo):
        code = main(["check", "keep.sql", "--base", "HEAD", "--db", str(db), "--format", "json"])
    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["verdict"] in ("changed", "drifted")
    assert "Traceback" not in capsys.readouterr().err


def test_check_added_sql_is_unverified(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    repo, db = _init_repo(tmp_path)
    (repo / "added.sql").write_text("SELECT order_id FROM orders\n", encoding="utf-8")
    _git(repo, "add", "added.sql")
    with _cwd(repo):
        code = main(["check", "--base", "HEAD", "--db", str(db), "--format", "text"])
    captured = capsys.readouterr()
    assert code == 3
    assert "unverified" in captured.out.lower()
    assert "added.sql" in captured.out
    assert "Traceback" not in captured.err


def test_check_untracked_sql_is_unverified(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    repo, db = _init_repo(tmp_path)
    (repo / "scratch.sql").write_text("SELECT order_id FROM orders\n", encoding="utf-8")
    with _cwd(repo):
        code = main(["check", "--base", "HEAD", "--db", str(db), "--format", "json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 3
    assert payload["verdict"] == "unverified"


def test_check_deleted_sql_is_changed(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    repo, db = _init_repo(tmp_path)
    (repo / "gone.sql").unlink()
    with _cwd(repo):
        auto = main(["check", "--base", "HEAD", "--db", str(db), "--format", "json"])
        auto_out = capsys.readouterr()
        explicit = main(["check", "gone.sql", "--base", "HEAD", "--db", str(db), "--format", "text"])
        explicit_out = capsys.readouterr()
    assert auto == 1
    assert json.loads(auto_out.out)["verdict"] in ("changed", "drifted")
    assert explicit == 1
    assert "deleted" in explicit_out.out
    assert "Traceback" not in auto_out.err + explicit_out.err


def test_check_renamed_sql_compares_old_path(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    repo, db = _init_repo(tmp_path)
    _git(repo, "mv", "oldname.sql", "newname.sql")
    with _cwd(repo):
        code = main(["check", "--base", "HEAD", "--db", str(db), "--format", "text"])
    captured = capsys.readouterr()
    assert code == 0
    assert "identical" in captured.out.lower() or "PASS" in captured.out
    assert "renamed from oldname.sql" in captured.out
    assert "Traceback" not in captured.err


def test_check_clean_tree_exit_0(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    repo, db = _init_repo(tmp_path)
    with _cwd(repo):
        code = main(["check", "--base", "HEAD", "--db", str(db), "--format", "text"])
    captured = capsys.readouterr()
    assert code == 0
    assert "no changed .sql files" in captured.out
    assert "Traceback" not in captured.err


def test_check_toml_key_is_optional_when_column_missing(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    repo, db = _init_repo(tmp_path)
    (repo / "sameout.toml").write_text('key = "order_id"\n', encoding="utf-8")
    _git(repo, "mv", "oldname.sql", "newname.sql")
    with _cwd(repo):
        code = main(["check", "newname.sql", "--base", "HEAD", "--db", str(db), "--format", "text"])
    captured = capsys.readouterr()
    assert code == 0
    assert "identical" in captured.out.lower() or "PASS" in captured.out
    assert "Traceback" not in captured.err


def test_check_discovers_sameout_toml_key(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    repo, db = _init_repo(tmp_path)
    (repo / "sameout.toml").write_text('key = "order_id"\n', encoding="utf-8")
    (repo / "keep.sql").write_text(
        "SELECT o.order_id, o.amount FROM orders o JOIN order_items i ON i.order_id = o.order_id\n",
        encoding="utf-8",
    )
    with _cwd(repo):
        code = main(["check", "keep.sql", "--base", "HEAD", "--db", str(db), "--format", "json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert any(item.get("code") == "fanout" for item in payload["findings"])


def test_unicode_sql_paths(tmp_path: Path) -> None:
    from sameout.git.repo import list_sql_changes

    repo, _ = _init_repo(tmp_path)
    _git(repo, "config", "core.quotePath", "true")
    tracked = repo / "müşteri.sql"
    tracked.write_text("SELECT 1")
    _git(repo, "add", tracked.name)
    _git(repo, "commit", "-m", "unicode")
    tracked.write_text("SELECT 2")
    (repo / "ürün.sql").write_text("SELECT 3")
    _git(repo, "mv", "oldname.sql", "sipariş.sql")
    changes = {c.path: c for c in list_sql_changes("HEAD", cwd=repo)}
    assert changes[tracked.name].status == "modified"
    assert changes["ürün.sql"].status == "added"
    assert changes["sipariş.sql"].old_path == "oldname.sql"


def test_unmatched_dbt_selector_is_usage_error(tmp_path: Path) -> None:
    repo, db = _init_repo(tmp_path)
    (repo / "dbt_project.yml").write_text("name: demo\n")
    (repo / "models").mkdir()
    with _cwd(repo):
        assert main(["check", "--base", "HEAD", "--select", "typo", "--db", str(db)]) == 2


def test_base_ignores_head_manifest(tmp_path: Path) -> None:
    repo, db = _init_repo(tmp_path)
    (repo / "dbt_project.yml").write_text("name: demo\n")
    (repo / "models").mkdir()
    model = repo / "models" / "orders.sql"
    model.write_text("SELECT 1 AS amount")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "model")
    model.write_text("SELECT 2 AS amount")
    (repo / "target").mkdir()
    node = {"resource_type": "model", "name": "orders", "compiled_code": model.read_text()}
    (repo / "target/manifest.json").write_text(json.dumps({"nodes": {"model.demo.orders": node}}))
    with _cwd(repo):
        assert main(["check", "--base", "HEAD", "--select", "orders", "--db", str(db)]) == 1


def test_selector_requires_dbt_project(tmp_path: Path) -> None:
    repo, db = _init_repo(tmp_path)
    with _cwd(repo):
        assert main(["check", "--base", "HEAD", "--select", "typo", "--db", str(db)]) == 2
