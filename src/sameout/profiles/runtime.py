"""Load dbt profiles.yml and map the active target onto sameout adapters."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal, cast
from urllib.parse import quote

from sameout.adapters.snowflake import SnowflakeSettings
from sameout.common.errors import UsageError
from sameout.common.model import FrozenModel
from sameout.dbt.resolve import DbtProject, load_yaml_mapping

_ENV_VAR = re.compile(
    r"""\{\{\s*env_var\(\s*['"]([^'"]+)['"]\s*(?:,\s*(['"])(.*?)\2)?\s*\)\s*\}\}"""
)
_JINJA = re.compile(r"\{\{|\{%")
_SECRET_KEYS = {
    "password",
    "pass",
    "private_key_passphrase",
    "token",
    "passcode",
}


class ProfileTarget(FrozenModel):
    profile: str
    target: str
    type: Literal["snowflake", "postgres", "duckdb"]
    values: dict[str, Any]
    path: Path

    def snowflake_settings(self) -> SnowflakeSettings:
        return SnowflakeSettings(
            account=_as_opt_str(self.values.get("account")),
            user=_as_opt_str(self.values.get("user")),
            password=_as_opt_str(self.values.get("password")),
            warehouse=_as_opt_str(self.values.get("warehouse")),
            database=_as_opt_str(self.values.get("database")),
            schema_name=_as_opt_str(self.values.get("schema")),
            role=_as_opt_str(self.values.get("role")),
            authenticator=_as_opt_str(self.values.get("authenticator")),
            private_key_path=_as_opt_str(self.values.get("private_key_path")),
            private_key_passphrase=_as_opt_str(self.values.get("private_key_passphrase")),
            token=_as_opt_str(self.values.get("token")),
        )

    def duckdb_path(self, *, project_root: Path | None = None) -> str:
        raw = _as_opt_str(self.values.get("path")) or ":memory:"
        if raw == ":memory:":
            return raw
        path = Path(raw)
        if not path.is_absolute() and project_root is not None:
            path = project_root / path
        return str(path)

    def postgres_dsn(self) -> str:
        host = _as_opt_str(self.values.get("host")) or "localhost"
        port = self.values.get("port") or 5432
        user = _as_opt_str(self.values.get("user")) or ""
        password = _as_opt_str(self.values.get("password"))
        dbname = _as_opt_str(self.values.get("dbname") or self.values.get("database"))
        if not dbname:
            raise UsageError("Postgres profile target requires dbname or database")
        auth = ""
        if user:
            auth = quote(user, safe="")
            if password:
                auth += ":" + quote(password, safe="")
            auth += "@"
        dsn = f"postgresql://{auth}{host}:{int(port)}/{quote(dbname, safe='')}"
        schema = _as_opt_str(self.values.get("schema"))
        if schema:
            dsn += f"?options={quote(f'-csearch_path={schema}', safe='')}"
        return dsn

    def redacted(self) -> dict[str, Any]:
        return _redact_mapping(self.values)


class RuntimeConnection(FrozenModel):
    adapter: str
    dialect: str
    db: str | None = None
    dsn: str | None = None
    snowflake_profile: SnowflakeSettings | None = None
    profile: ProfileTarget | None = None


def find_profiles_file(
    *,
    profiles_dir: str | Path | None = None,
    project_dir: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path | None:
    env = environ if environ is not None else os.environ
    candidates: list[Path] = []
    if profiles_dir:
        candidates.append(Path(profiles_dir) / "profiles.yml")
    env_dir = env.get("DBT_PROFILES_DIR")
    if env_dir:
        candidates.append(Path(env_dir) / "profiles.yml")
    if project_dir is not None:
        candidates.append(project_dir / "profiles.yml")
    candidates.append(Path.home() / ".dbt" / "profiles.yml")
    seen: set[Path] = set()
    for candidate in candidates:
        resolved = candidate if not candidate.exists() else candidate.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if candidate.is_file():
            return candidate
    return None


def load_profile_target(
    project: DbtProject,
    *,
    profile: str | None = None,
    target: str | None = None,
    profiles_dir: str | Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> ProfileTarget | None:
    path = find_profiles_file(
        profiles_dir=profiles_dir, project_dir=project.root, environ=environ
    )
    if path is None:
        return None
    data = load_yaml_mapping(path)
    rendered = render_env_vars(data, environ=environ)
    if not isinstance(rendered, dict):
        raise UsageError(f"invalid profiles.yml: {path}")
    profile_name = profile or project.profile
    if not profile_name:
        raise UsageError("dbt profile name is missing; set profile: in dbt_project.yml or pass --profile")
    block = rendered.get(profile_name)
    if not isinstance(block, dict):
        raise UsageError(f"profile {profile_name!r} not found in {path}")
    outputs = block.get("outputs")
    if not isinstance(outputs, dict) or not outputs:
        raise UsageError(f"profile {profile_name!r} has no outputs in {path}")
    target_name = target or _as_opt_str(block.get("target")) or "dev"
    output = outputs.get(target_name)
    if not isinstance(output, dict):
        raise UsageError(f"target {target_name!r} not found in profile {profile_name!r}")
    adapter_type = str(output.get("type") or "").strip().lower()
    if adapter_type not in {"snowflake", "postgres", "duckdb"}:
        raise UsageError(
            f"unsupported dbt adapter type {adapter_type!r} in {path}; "
            "expected snowflake, postgres, or duckdb"
        )
    values = {str(key): value for key, value in output.items()}
    return ProfileTarget(
        profile=profile_name,
        target=target_name,
        type=cast(Literal["snowflake", "postgres", "duckdb"], adapter_type),
        values=values,
        path=path,
    )


def resolve_runtime_connection(
    *,
    adapter: str | None = None,
    dsn: str | None = None,
    db: str | None = None,
    dialect: str | None = None,
    project: DbtProject | None = None,
    profile: str | None = None,
    target: str | None = None,
    profiles_dir: str | Path | None = None,
    toml_snowflake: SnowflakeSettings | None = None,
    environ: Mapping[str, str] | None = None,
) -> RuntimeConnection:
    env = environ if environ is not None else os.environ
    loaded = None
    if project is not None:
        loaded = load_profile_target(
            project,
            profile=profile,
            target=target,
            profiles_dir=profiles_dir,
            environ=env,
        )
    cli_adapter = (adapter or "").strip().lower() or None
    cli_target = (dsn or db or "").strip() or None
    chosen = cli_adapter
    if chosen is None and cli_target:
        chosen = _adapter_from_target(cli_target)
    if chosen is None and loaded is not None:
        chosen = loaded.type
    if chosen is None and _snowflake_configured(toml_snowflake, env):
        chosen = "snowflake"
    if chosen is None:
        raise UsageError(
            "--db or --dsn is required unless a dbt profiles.yml target or Snowflake env/config is available"
        )
    dialect_name = (dialect or chosen).strip().lower()
    if chosen == "snowflake":
        snowflake_profile = loaded.snowflake_settings() if loaded and loaded.type == "snowflake" else None
        dsn_value = cli_target if cli_target and cli_target.lower().startswith("snowflake://") else None
        return RuntimeConnection(
            adapter="snowflake",
            dialect=dialect_name if dialect else "snowflake",
            dsn=dsn_value,
            snowflake_profile=snowflake_profile,
            profile=loaded,
        )
    if chosen in {"postgres", "postgresql", "pg"}:
        dsn_value = cli_target
        if not dsn_value and loaded is not None and loaded.type == "postgres":
            dsn_value = loaded.postgres_dsn()
        if not dsn_value:
            raise UsageError("Postgres requires --db, --dsn, or a postgres profiles.yml target")
        return RuntimeConnection(
            adapter="postgres",
            dialect=dialect_name if dialect else "postgres",
            db=dsn_value,
            dsn=dsn_value,
            profile=loaded,
        )
    db_value = cli_target
    if not db_value and loaded is not None and loaded.type == "duckdb":
        db_value = loaded.duckdb_path(project_root=project.root if project else None)
    if not db_value:
        raise UsageError("--db or --dsn is required")
    return RuntimeConnection(
        adapter="duckdb",
        dialect=dialect_name if dialect else "duckdb",
        db=db_value,
        profile=loaded,
    )


def render_env_vars(value: Any, *, environ: Mapping[str, str] | None = None) -> Any:
    env = environ if environ is not None else os.environ
    if isinstance(value, dict):
        return {key: render_env_vars(item, environ=env) for key, item in value.items()}
    if isinstance(value, list):
        return [render_env_vars(item, environ=env) for item in value]
    if not isinstance(value, str):
        return value
    rendered = _ENV_VAR.sub(lambda match: _env_var_value(match, env), value)
    if _JINJA.search(rendered):
        raise UsageError(
            "profiles.yml contains unsupported Jinja; only env_var('NAME') and "
            "env_var('NAME', 'default') are allowed"
        )
    return rendered


def redact_text(message: str, target: ProfileTarget | None) -> str:
    if target is None:
        return message
    redacted = message
    for key, value in target.values.items():
        if str(key).lower() in _SECRET_KEYS and value:
            redacted = redacted.replace(str(value), "***")
    return redacted


def _env_var_value(match: re.Match[str], env: Mapping[str, str]) -> str:
    name = match.group(1)
    default = match.group(3)
    if name in env and env[name] != "":
        return env[name]
    if default is not None:
        return default
    raise UsageError(f"profiles.yml env_var({name!r}) is not set")


def _adapter_from_target(target: str) -> str:
    lowered = target.lower()
    if lowered.startswith("postgres://") or lowered.startswith("postgresql://"):
        return "postgres"
    if lowered.startswith("snowflake://"):
        return "snowflake"
    return "duckdb"


def _snowflake_configured(toml: SnowflakeSettings | None, env: Mapping[str, str]) -> bool:
    if env.get("SNOWFLAKE_ACCOUNT"):
        return True
    return bool(toml and toml.account)


def _as_opt_str(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return str(value)


def _redact_mapping(values: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in values.items():
        if str(key).lower() in _SECRET_KEYS and value:
            out[str(key)] = "***"
        else:
            out[str(key)] = value
    return out
