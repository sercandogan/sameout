from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import duckdb
import pytest

from sameout.adapters.snowflake import SnowflakeSettings, resolve_snowflake_settings
from sameout.cli import main
from sameout.common.errors import UsageError
from sameout.dbt.resolve import load_dbt_project, select_models
from sameout.profiles.runtime import (
    find_profiles_file,
    load_profile_target,
    redact_text,
    render_env_vars,
    resolve_runtime_connection,
)

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "dbt_project"


def test_env_var_rendering_and_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SNOWFLAKE_USER", "from_env")
    rendered = render_env_vars(
        {
            "user": "{{ env_var('SNOWFLAKE_USER') }}",
            "account": "{{ env_var('MISSING_ACCOUNT', 'fallback_acct') }}",
        }
    )
    assert rendered["user"] == "from_env"
    assert rendered["account"] == "fallback_acct"


def test_env_var_missing_without_default_errors() -> None:
    with pytest.raises(UsageError, match="env_var"):
        render_env_vars("{{ env_var('DEFINITELY_MISSING_SAMEOUT') }}", environ={})


def test_unsupported_jinja_in_profiles_is_rejected() -> None:
    with pytest.raises(UsageError, match="unsupported Jinja"):
        render_env_vars("{{ custom_macro() }}", environ={})


def test_profiles_dir_and_env_search(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = load_dbt_project(FIXTURE)
    custom = tmp_path / "profiles"
    custom.mkdir()
    (custom / "profiles.yml").write_text(
        "sameout_demo:\n  target: dev\n  outputs:\n    dev:\n      type: duckdb\n      path: from_flag.duckdb\n",
        encoding="utf-8",
    )
    found = find_profiles_file(profiles_dir=custom, project_dir=project.root)
    assert found == custom / "profiles.yml"
    env_dir = tmp_path / "env_profiles"
    env_dir.mkdir()
    (env_dir / "profiles.yml").write_text(
        "sameout_demo:\n  target: dev\n  outputs:\n    dev:\n      type: duckdb\n      path: from_env.duckdb\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DBT_PROFILES_DIR", str(env_dir))
    found_env = find_profiles_file(project_dir=tmp_path / "no-project")
    assert found_env == env_dir / "profiles.yml"
    target = load_profile_target(project, profiles_dir=custom)
    assert target is not None
    assert target.duckdb_path(project_root=project.root).endswith("from_flag.duckdb")


def test_project_profiles_and_target_switch() -> None:
    project = load_dbt_project(FIXTURE)
    duck = load_profile_target(project, target="dev")
    assert duck is not None
    assert duck.type == "duckdb"
    snow = load_profile_target(project, target="snowflake", environ={})
    assert snow is not None
    settings = snow.snowflake_settings()
    assert settings.account == "xy12345.us-east-1"
    assert settings.user == "analyst"
    assert settings.warehouse == "TRANSFORM"
    assert settings.password == "profile_secret"
    pg = load_profile_target(project, target="postgres", environ={})
    assert pg is not None
    dsn = pg.postgres_dsn()
    assert dsn.startswith("postgresql://analyst:")
    assert "pg_secret" in dsn
    assert "analytics" in dsn


def test_secret_redaction_in_profile_errors() -> None:
    project = load_dbt_project(FIXTURE)
    snow = load_profile_target(project, target="snowflake", environ={})
    assert snow is not None
    assert snow.redacted()["password"] == "***"
    leaked = redact_text("login failed for password profile_secret", snow)
    assert "profile_secret" not in leaked
    assert "***" in leaked


def test_precedence_cli_env_toml_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    project = load_dbt_project(FIXTURE)
    profile = load_profile_target(project, target="snowflake", environ={})
    assert profile is not None
    monkeypatch.setenv("SNOWFLAKE_WAREHOUSE", "ENV_WH")
    monkeypatch.setenv("SNOWFLAKE_USER", "env_user")
    settings = resolve_snowflake_settings(
        dsn="snowflake://dsn_user:dsn_secret@dsn_acct/DB/SCH?warehouse=DSN_WH",
        toml=SnowflakeSettings(warehouse="TOML_WH", role="TOML_ROLE"),
        profile=profile.snowflake_settings(),
    )
    assert settings.account == "dsn_acct"
    assert settings.user == "dsn_user"
    assert settings.password == "dsn_secret"
    assert settings.warehouse == "DSN_WH"
    assert settings.role == "TOML_ROLE"
    env_over_toml = resolve_snowflake_settings(
        toml=SnowflakeSettings(account="toml_acct", user="toml_user", password="toml_secret"),
        profile=profile.snowflake_settings(),
    )
    assert env_over_toml.user == "env_user"
    assert env_over_toml.warehouse == "ENV_WH"
    assert env_over_toml.account == "toml_acct"


def test_runtime_connection_from_duckdb_profile() -> None:
    project = load_dbt_project(FIXTURE)
    runtime = resolve_runtime_connection(project=project, target="dev")
    assert runtime.adapter == "duckdb"
    assert runtime.dialect == "duckdb"
    assert runtime.db is not None
    assert runtime.db.endswith("warehouse.duckdb")


def test_cli_db_overrides_profile(tmp_path: Path) -> None:
    project = load_dbt_project(FIXTURE)
    override = tmp_path / "override.duckdb"
    runtime = resolve_runtime_connection(project=project, db=str(override), target="snowflake")
    assert runtime.adapter == "duckdb"
    assert runtime.db == str(override)


def test_select_model_path_and_tag() -> None:
    project = load_dbt_project(FIXTURE)
    by_name = select_models(project, ["fct_orders"])
    assert by_name == ["models/marts/fct_orders.sql"]
    by_path = select_models(project, ["path:models/marts"])
    assert "models/marts/fct_orders.sql" in by_path
    assert "models/staging/stg_orders.sql" not in by_path
    by_tag = select_models(project, ["tag:finance"])
    assert by_tag == ["models/marts/fct_orders.sql"]
    staging = select_models(project, ["tag:staging"])
    assert "models/staging/stg_orders.sql" in staging
    assert "models/staging/stg_customers.sql" in staging
    repeated = select_models(project, ["fct_orders", "stg_customers"])
    assert set(repeated) == {"models/marts/fct_orders.sql", "models/staging/stg_customers.sql"}
    comma_union = select_models(project, ["fct_orders stg_orders"])
    assert set(comma_union) == {"models/marts/fct_orders.sql", "models/staging/stg_orders.sql"}
    intersection = select_models(project, ["path:models/marts,tag:finance"])
    assert intersection == ["models/marts/fct_orders.sql"]


def test_cli_profiles_dir_and_target_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = tmp_path / "dbt_project"
    shutil.copytree(FIXTURE, repo)
    custom = tmp_path / "custom_profiles"
    custom.mkdir()
    (custom / "profiles.yml").write_text(
        "sameout_demo:\n"
        "  target: ci\n"
        "  outputs:\n"
        "    ci:\n"
        "      type: duckdb\n"
        "      path: warehouse.duckdb\n"
        "    snowflake:\n"
        "      type: snowflake\n"
        "      account: xy12345.us-east-1\n"
        "      user: analyst\n"
        "      password: leaked_profile_secret\n",
        encoding="utf-8",
    )
    db = repo / "warehouse.duckdb"
    con = duckdb.connect(str(db))
    con.execute("CREATE SCHEMA staging")
    con.execute(
        "CREATE TABLE staging.stg_orders AS "
        "SELECT 1 AS order_id, 1 AS customer_id, 10.0 AS amount, 'paid' AS status"
    )
    con.execute("CREATE TABLE staging.stg_customers AS SELECT 1 AS customer_id, 'east' AS region")
    con.close()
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
    previous = Path.cwd()
    os.chdir(repo)
    try:
        code = main(
            [
                "check",
                "--base",
                "HEAD",
                "--profiles-dir",
                str(custom),
                "--target",
                "ci",
                "--format",
                "json",
            ]
        )
        payload = capsys.readouterr().out
        assert code == 0
        assert "identical" in payload or "equivalent" in payload
        snow = main(["check", "--base", "HEAD", "--profiles-dir", str(custom), "--target", "snowflake"])
        err = capsys.readouterr().err
        assert snow == 2
        assert "sameout[snowflake]" in err
        assert "leaked_profile_secret" not in err
        monkeypatch.setenv("SNOWFLAKE_PASSWORD", "env_leaked_secret")
        snow_env = main(
            ["check", "--base", "HEAD", "--profiles-dir", str(custom), "--target", "snowflake"]
        )
        err_env = capsys.readouterr().err
        assert snow_env == 2
        assert "env_leaked_secret" not in err_env
    finally:
        os.chdir(previous)


def test_cli_fuzz_select(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = tmp_path / "dbt_project"
    shutil.copytree(FIXTURE, repo)
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "dev"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=repo, check=True, capture_output=True)
    previous = Path.cwd()
    os.chdir(repo)
    try:
        code = main(
            [
                "fuzz",
                "--base",
                "HEAD",
                "--select",
                "stg_orders",
                "--max-examples",
                "10",
                "--seed",
                "0",
                "--format",
                "json",
            ]
        )
        out = capsys.readouterr().out
    finally:
        os.chdir(previous)
    assert code == 0
    assert "identical" in out or "equivalent" in out
