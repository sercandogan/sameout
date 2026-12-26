from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import duckdb
import pytest

from sameout.cli import main
from sameout.common.errors import UsageError
from sameout.dbt.resolve import (
    find_dbt_project,
    is_model_sql,
    list_model_sql,
    load_dbt_project,
    load_dbt_schema,
    parse_simple_yaml,
    preprocess_dbt_sql,
    resolve_model_sql,
)

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "dbt_project"


@contextmanager
def _cwd(path: Path) -> Iterator[None]:
    previous = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


def _copy_project(tmp_path: Path, *, with_target: bool = True) -> Path:
    dest = tmp_path / "dbt_project"
    shutil.copytree(FIXTURE, dest)
    if not with_target:
        shutil.rmtree(dest / "target")
    return dest


def _build_dbt_warehouse(path: Path) -> None:
    if path.exists():
        path.unlink()
    con = duckdb.connect(str(path))
    con.execute("CREATE SCHEMA raw")
    con.execute("CREATE SCHEMA staging")
    con.execute(
        """
        CREATE TABLE raw.orders AS
        SELECT i AS order_id, 1 + (i % 5) AS customer_id,
               CAST(10 + i AS DOUBLE) AS amount,
               CASE WHEN i % 4 = 0 THEN 'refund' ELSE 'paid' END AS status
        FROM range(1, 21) r(i)
        """
    )
    con.execute(
        """
        CREATE TABLE raw.customers AS
        SELECT i AS customer_id,
               CASE WHEN i % 3 = 0 THEN 'west' WHEN i % 3 = 1 THEN 'east' ELSE 'north' END AS region
        FROM range(1, 6) r(i)
        """
    )
    con.execute(
        """
        CREATE TABLE staging.stg_orders AS
        SELECT order_id, customer_id, amount, status FROM raw.orders WHERE status = 'paid'
        """
    )
    con.execute("CREATE TABLE staging.stg_customers AS SELECT customer_id, region FROM raw.customers")
    con.execute("CREATE VIEW stg_orders AS SELECT * FROM staging.stg_orders")
    con.execute("CREATE VIEW stg_customers AS SELECT * FROM staging.stg_customers")
    con.close()


def test_simple_yaml_parses_dbt_project_and_schema() -> None:
    project = parse_simple_yaml((FIXTURE / "dbt_project.yml").read_text(encoding="utf-8"))
    assert project["name"] == "sameout_demo"
    assert project["model-paths"] == ["models"]
    schema = parse_simple_yaml((FIXTURE / "models" / "schema.yml").read_text(encoding="utf-8"))
    orders = schema["sources"][0]["tables"][0]
    assert orders["name"] == "orders"
    status = next(col for col in orders["columns"] if col["name"] == "status")
    accepted = status["tests"][0]["accepted_values"]["values"]
    assert accepted == ["paid", "refund"]


def test_auto_detect_and_ignore_non_models() -> None:
    project = find_dbt_project(FIXTURE)
    assert project is not None
    models = list_model_sql(project)
    assert "models/staging/stg_orders.sql" in models
    assert "models/marts/fct_orders.sql" in models
    assert all(not path.startswith("macros/") and not path.startswith("tests/") for path in models)
    assert is_model_sql(FIXTURE / "models" / "staging" / "stg_orders.sql", project)
    assert not is_model_sql(FIXTURE / "macros" / "cents_to_dollars.sql", project)
    assert not is_model_sql(FIXTURE / "tests" / "assert_orders_positive.sql", project)


def test_manifest_and_compiled_resolution() -> None:
    project = load_dbt_project(FIXTURE)
    resolved = resolve_model_sql("models/marts/fct_orders.sql", project=project)
    assert resolved.mode == "manifest"
    assert "staging.stg_orders" in resolved.sql
    assert "{{" not in resolved.sql
    compiled_only = resolve_model_sql(
        "models/staging/stg_orders.sql",
        project=project,
        manifest=FIXTURE / "missing-manifest.json",
    )
    assert compiled_only.mode == "compiled"
    assert "raw.orders" in compiled_only.sql


def test_fallback_preprocessor_ref_source_config_var() -> None:
    project = load_dbt_project(FIXTURE)
    sql = (FIXTURE / "models" / "staging" / "stg_orders.sql").read_text(encoding="utf-8")
    rendered, warnings = preprocess_dbt_sql(sql, project=project, model_name="stg_orders")
    assert "{{" not in rendered
    assert "raw.orders" in rendered
    assert "status = 'paid'" in rendered
    assert "''paid''" not in rendered
    assert "config" not in rendered
    fct = (FIXTURE / "models" / "marts" / "fct_orders.sql").read_text(encoding="utf-8")
    rendered_fct, _ = preprocess_dbt_sql(fct, project=project)
    assert "stg_orders" in rendered_fct
    assert "stg_customers" in rendered_fct
    _ = warnings


def test_fallback_warns_on_custom_macros(tmp_path: Path) -> None:
    project = load_dbt_project(FIXTURE)
    with pytest.raises(UsageError, match="Jinja|--manifest|--dbt-compile"):
        resolve_model_sql(
            "models/marts/fct_custom.sql",
            project=project,
            manifest=tmp_path / "nope.json",
        )


def test_cli_dbt_resolve_and_sql_snowflake(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project = _copy_project(tmp_path)
    with _cwd(project):
        assert main(["dbt", "list"]) == 0
        listed = capsys.readouterr().out
        assert "models/marts/fct_orders.sql" in listed
        assert main(["dbt", "resolve", "models/staging/stg_orders.sql"]) == 0
        resolved = capsys.readouterr().out
        assert "raw.orders" in resolved
        code = main(
            [
                "sql",
                "--old",
                "models/marts/fct_orders.sql",
                "--new",
                "models/marts/fct_orders.sql",
                "--dialect",
                "snowflake",
                "--dbt-project",
                str(project),
            ]
        )
    assert code == 0
    out = capsys.readouterr().out
    assert "dialect=snowflake" in out
    assert "HASH(" in out
    assert "staging.stg_orders" in out
    assert "{{" not in out


def test_base_manifest_vs_head_manifest(tmp_path: Path) -> None:
    project = _copy_project(tmp_path)
    head = json.loads((project / "target" / "manifest.json").read_text(encoding="utf-8"))
    base = json.loads(json.dumps(head))
    base["nodes"]["model.sameout_demo.fct_orders"]["compiled_code"] = (
        "select o.order_id, c.region, o.amount\n"
        "from staging.stg_orders as o\n"
        "join staging.stg_customers as c on c.customer_id = o.customer_id\n"
        "where o.amount > 0\n"
    )
    base_path = tmp_path / "base-manifest.json"
    base_path.write_text(json.dumps(base), encoding="utf-8")
    loaded = load_dbt_project(project)
    head_sql = resolve_model_sql(
        "models/marts/fct_orders.sql",
        project=loaded,
        manifest=project / "target" / "manifest.json",
    )
    base_sql = resolve_model_sql(
        "models/marts/fct_orders.sql",
        project=loaded,
        manifest=base_path,
    )
    assert "where o.amount > 0" in base_sql.sql
    assert "where o.amount > 0" not in head_sql.sql


def test_git_check_on_dbt_models(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _copy_project(tmp_path, with_target=False)
    db = tmp_path / "wh.duckdb"
    _build_dbt_warehouse(db)
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "dev"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=repo, check=True, capture_output=True)
    model = repo / "models" / "marts" / "fct_orders.sql"
    model.write_text(
        "{{ config(materialized='table') }}\n"
        "select o.order_id, c.region, o.amount\n"
        "from {{ ref('stg_orders') }} as o\n"
        "inner join {{ ref('stg_customers') }} as c on c.customer_id = o.customer_id\n",
        encoding="utf-8",
    )
    with _cwd(repo):
        code = main(
            [
                "check",
                "models/marts/fct_orders.sql",
                "--base",
                "HEAD",
                "--db",
                str(db),
                "--format",
                "json",
            ]
        )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["verdict"] in {"identical", "equivalent"}
    assert (repo / "models" / "marts" / "fct_orders.sql").read_text(encoding="utf-8").startswith("{{")


def test_git_check_base_manifest_slim_ci(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _copy_project(tmp_path, with_target=True)
    db = tmp_path / "wh.duckdb"
    _build_dbt_warehouse(db)
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "dev"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=repo, check=True, capture_output=True)
    head = json.loads((repo / "target" / "manifest.json").read_text(encoding="utf-8"))
    base_path = tmp_path / "prod-manifest.json"
    base_path.write_text(json.dumps(head), encoding="utf-8")
    with _cwd(repo):
        code = main(
            [
                "check",
                "models/marts/fct_orders.sql",
                "--base",
                "HEAD",
                "--db",
                str(db),
                "--base-manifest",
                str(base_path),
                "--manifest",
                str(repo / "target" / "manifest.json"),
                "--format",
                "json",
            ]
        )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["verdict"] == "identical"


def test_fuzz_uses_schema_yml_hints(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project = _copy_project(tmp_path, with_target=False)
    schema = load_dbt_schema(load_dbt_project(project))
    status = schema["orders"].column("status")
    assert status is not None
    assert status.accepted_values == ("paid", "refund")
    assert schema["stg_orders"].column("order_id") is not None
    assert schema["stg_orders"].column("order_id").not_null is True  # type: ignore[union-attr]
    old = tmp_path / "old.sql"
    new = tmp_path / "new.sql"
    old.write_text("select order_id, status from stg_orders\n", encoding="utf-8")
    new.write_text("select order_id, status from stg_orders where status = 'paid'\n", encoding="utf-8")
    with _cwd(project):
        code = main(
            [
                "fuzz",
                "--old",
                str(old),
                "--new",
                str(new),
                "--dbt-project",
                str(project),
                "--max-examples",
                "40",
                "--seed",
                "0",
                "--format",
                "json",
            ]
        )
    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["verdict"] == "changed"
    rows = payload["counterexample"]["tables"]["stg_orders"]
    statuses = {row["status"] for row in rows if row.get("status") is not None}
    assert statuses <= {"paid", "refund"}


def test_zero_flag_check_inside_dbt_repo(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DBT_PROFILES_DIR", raising=False)
    repo = _copy_project(tmp_path, with_target=False)
    _build_dbt_warehouse(repo / "warehouse.duckdb")
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "dev"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=repo, check=True, capture_output=True)
    model = repo / "models" / "marts" / "fct_orders.sql"
    model.write_text(
        "{{ config(materialized='table', tags=['finance']) }}\n"
        "select o.order_id, c.region, o.amount\n"
        "from {{ ref('stg_orders') }} as o\n"
        "inner join {{ ref('stg_customers') }} as c on c.customer_id = o.customer_id\n",
        encoding="utf-8",
    )
    with _cwd(repo):
        code = main(["check", "--base", "HEAD", "--format", "json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["verdict"] in {"identical", "equivalent"}
    assert payload.get("dialect") == "duckdb" or payload.get("checks")


def test_cli_select_filters_models(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project = _copy_project(tmp_path)
    with _cwd(project):
        assert main(["dbt", "list", "-s", "tag:finance"]) == 0
        listed = capsys.readouterr().out
        assert listed.strip() == "models/marts/fct_orders.sql"
        assert main(["dbt", "list", "--select", "path:models/staging"]) == 0
        staging = capsys.readouterr().out
        assert "stg_orders.sql" in staging
        assert "fct_orders.sql" not in staging
    subprocess.run(["git", "init"], cwd=project, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=project, check=True)
    subprocess.run(["git", "config", "user.name", "dev"], cwd=project, check=True)
    subprocess.run(["git", "add", "."], cwd=project, check=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=project, check=True, capture_output=True)
    with _cwd(project):
        code = main(
            [
                "sql",
                "--base",
                "HEAD",
                "--select",
                "fct_orders",
                "--dialect",
                "snowflake",
            ]
        )
        out = capsys.readouterr().out
    assert code == 0
    assert "dialect=snowflake" in out
    assert "staging.stg_orders" in out


def test_dbt_compile_missing_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project = _copy_project(tmp_path, with_target=False)
    with _cwd(project):
        code = main(["dbt", "resolve", "models/staging/stg_orders.sql", "--dbt-compile"])
    captured = capsys.readouterr()
    if shutil.which("dbt") is None:
        assert code == 2
        assert "dbt compile" in captured.err or "dbt CLI" in captured.err
    else:
        assert code in {0, 2}


def test_dbt_selected_model_uses_filename_config(tmp_path, monkeypatch, capsys):
    repo = _copy_project(tmp_path, with_target=False)
    monkeypatch.chdir(repo)
    model = repo / "models/marts/fct_orders.sql"
    model.write_text("SELECT 1 order_id, 2 item_id, 10 amount")
    subprocess.run(["git", "init", "-q"], check=True)
    subprocess.run(["git", "add", "."], check=True)
    subprocess.run(
        ["git", "-c", "user.name=test", "-c", "user.email=t@example.com", "commit", "-qm", "base"], check=True
    )
    model.write_text("SELECT 1 order_id, 2 item_id, 11 amount")
    Path("sameout.toml").write_text('[models.fct_orders]\nkey = ["order_id", "item_id"]\n')
    args = ["--base", "HEAD", "--select", "fct_orders"]
    assert main(["check", *args, "--db", ":memory:", "--format", "json"]) == 1
    findings = json.loads(capsys.readouterr().out)["findings"]
    assert any(f.get("key") == ["order_id", "item_id"] for f in findings)
    assert main(["sql", *args, "--dialect", "duckdb"]) == 0
    assert 'GROUP BY "order_id", "item_id"' in capsys.readouterr().out


@pytest.mark.parametrize("artifact", ["manifest", "compiled", "no_source"])
def test_stale_head_cannot_mask_edit(tmp_path, monkeypatch, artifact):
    from tests.test_git_check import _git, _init_repo

    repo, db = _init_repo(tmp_path)
    monkeypatch.chdir(repo)
    Path("dbt_project.yml").write_text("name: demo\n")
    model = Path("models/orders.sql")
    model.parent.mkdir()
    model.write_text("SELECT 1 AS x")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "baseline")
    compiled = Path("target/compiled/demo/models/orders.sql")
    compiled.parent.mkdir(parents=True)
    compiled.write_text(model.read_text())
    if artifact != "compiled":
        node = {"resource_type": "model", "name": "orders", "compiled_code": model.read_text()}
        if artifact == "manifest":
            node["raw_code"] = model.read_text()
        Path("target/manifest.json").write_text(json.dumps({"nodes": {"model.demo.orders": node}}))
    model.write_text("SELECT 2 AS x")
    assert main(["check", "--base", "HEAD", "--db", str(db)]) == 1


def test_missing_required_var_is_unverified(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(_copy_project(tmp_path, with_target=False))
    path = Path("models/marts/fct_orders.sql")
    path.write_text("SELECT CAST({{ var('required_rate') }} AS INTEGER) AS x")
    assert main(["query", "--old", str(path), "--new", str(path), "--db", ":memory:"]) == 3
    assert "required_rate" in capsys.readouterr().err


def test_nested_project_selector(tmp_path, monkeypatch, capsys):
    from tests.test_git_check import _git, _init_repo

    repo, db = _init_repo(tmp_path)
    monkeypatch.chdir(repo)
    path = Path("analytics/models/orders.sql")
    path.parent.mkdir(parents=True)
    Path("analytics/dbt_project.yml").write_text("name: demo\n")
    path.write_text("SELECT 1 AS x")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "project")
    path.write_text("SELECT 2 AS x")
    args = ["--base", "HEAD", "--dbt-project", "analytics", "--select", "orders"]
    assert main(["check", *args, "--db", str(db)]) == 1
    assert main(["sql", *args, "--dialect", "duckdb"]) == 0
    assert "SELECT 2 AS x" in capsys.readouterr().out
