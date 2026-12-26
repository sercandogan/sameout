"""sameout.toml configuration."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import ConfigDict, Field, ValidationError, field_validator

from sameout.adapters.snowflake import SnowflakeSettings
from sameout.common.errors import UsageError
from sameout.common.keys import Key
from sameout.common.model import FrozenModel

DEFAULT_CONFIG_NAME = "sameout.toml"


class DbtSettings(FrozenModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    project_dir: str | None = None
    manifest: str | None = None
    base_manifest: str | None = None
    schema_name: str | None = Field(default=None, alias="schema")
    compile: bool = False

    @field_validator("project_dir", "manifest", "base_manifest", "schema_name", mode="before")
    @classmethod
    def empty_as_none(cls, value: Any) -> Any:
        if value is None or value == "":
            return None
        return value


ComparisonMode = Literal["strict", "statistical"]
CheckAction = Literal["error", "info"]


class StatisticalChecks(FrozenModel):
    row_count: CheckAction = "error"
    null_rate: CheckAction = "error"
    nonfinite_rate: CheckAction = "error"
    numeric_drift: CheckAction = "error"
    categorical_drift: CheckAction = "error"
    fanout: Literal["info", "off"] = "info"
    key_groups: Literal["info", "off"] = "info"


class SchemaPolicy(FrozenModel):
    allow_added_columns: bool = False
    allow_type_changes: bool = False
    allow_removed_columns: bool = False
    allow_reordered_columns: bool = False


class ModelSettings(FrozenModel):
    schema_policy: SchemaPolicy = Field(default_factory=SchemaPolicy, alias="schema")
    mode: ComparisonMode = "strict"
    checks: StatisticalChecks = Field(default_factory=StatisticalChecks)
    row_count_pct: float = 0.0
    psi: float = 0.1
    null_rate_delta: float = 0.0
    nonfinite_rate_delta: float | None = Field(default=None, ge=0, le=1)
    numeric_psi: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    categorical_psi: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    float_decimals: int = 6
    key: Key | None = None
    alpha: float = 0.05
    topk: int = 20
    js: float = 0.1


class Config(ModelSettings):
    model_config = ConfigDict(extra="ignore", frozen=True)

    models: dict[str, ModelSettings] = Field(default_factory=dict)
    allow_nondeterministic: bool = False
    timeout_s: float = Field(default=30.0, gt=0)
    require_key: bool = True
    snowflake: SnowflakeSettings = Field(default_factory=SnowflakeSettings)
    dbt: DbtSettings = Field(default_factory=DbtSettings)

    @field_validator("key", mode="before")
    @classmethod
    def empty_key_as_none(cls, value: Any) -> Any:
        return None if value == "" else value

    def for_model(
        self, path: str | Path, *, key: Key | None = None, mode: ComparisonMode | None = None
    ) -> Config:
        """Apply only explicit model settings, then CLI overrides."""
        model = self.models.get(Path(path).stem)
        updates = model.model_dump(exclude_unset=True) if model else {}
        if "checks" in updates:
            updates["checks"] = self.checks.model_copy(update=updates["checks"])
        if "schema_policy" in updates:
            updates["schema_policy"] = self.schema_policy.model_copy(update=updates["schema_policy"])
        if key is not None:
            updates["key"] = key
        if "key" in updates:
            updates["require_key"] = True
        if mode is not None:
            updates["mode"] = mode
        return self.model_copy(update=updates)

    def merged(
        self,
        *,
        key: Key | None = None,
        allow_nondeterministic: bool | None = None,
        float_decimals: int | None = None,
        require_key: bool | None = None,
        timeout_s: float | None = None,
    ) -> Config:
        updates: dict[str, Any] = {}
        if key is not None:
            updates["key"] = key
        if require_key is not None:
            updates["require_key"] = require_key
        if allow_nondeterministic is not None:
            updates["allow_nondeterministic"] = allow_nondeterministic
        if float_decimals is not None:
            updates["float_decimals"] = float_decimals
        if timeout_s is not None:
            updates["timeout_s"] = timeout_s
        return self.model_copy(update=updates) if updates else self


def load_config(path: str | Path | None = None, *, search_from: Path | None = None) -> Config:
    cfg_path = Path(path) if path is not None else _discover_config(search_from)
    if cfg_path is None:
        personal = os.environ.get("SAMEOUT_CONFIG")
        if not personal:
            return Config()
        cfg_path = Path(personal).expanduser()
    if not cfg_path.is_file():
        raise UsageError(f"config file not found: {cfg_path}")
    try:
        data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise UsageError(f"invalid TOML in {cfg_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise UsageError(f"invalid config in {cfg_path}")
    section = data.get("sameout", data)
    if not isinstance(section, dict):
        raise UsageError("config [sameout] must be a table")
    snowflake_section = data.get("snowflake", {})
    if snowflake_section is None:
        snowflake_section = {}
    if not isinstance(snowflake_section, dict):
        raise UsageError("config [snowflake] must be a table")
    dbt_section = data.get("dbt", {})
    if dbt_section is None:
        dbt_section = {}
    if not isinstance(dbt_section, dict):
        raise UsageError("config [dbt] must be a table")
    payload = dict(section)
    for name in ("checks", "models", "schema"):
        if section is not data and name in data:
            if name in section:
                raise UsageError(f"configure either [{name}] or [sameout.{name}]")
            payload[name] = data[name]
    payload["snowflake"] = snowflake_section
    payload["dbt"] = dbt_section
    try:
        return Config.model_validate(payload)
    except ValidationError as exc:
        raise UsageError(_format_config_error(exc)) from exc


def _format_config_error(exc: ValidationError) -> str:
    error = exc.errors()[0]
    loc = ".".join(str(part) for part in error.get("loc", ()))
    message = str(error.get("msg") or "invalid value")
    if loc:
        return f"config {loc} is invalid: {message}"
    return f"config is invalid: {message}"


def _discover_config(search_from: Path | None) -> Path | None:
    candidates = [Path(DEFAULT_CONFIG_NAME)]
    if search_from is not None:
        candidates.append(search_from / DEFAULT_CONFIG_NAME)
    seen: set[Path] = set()
    for candidate in candidates:
        resolved = candidate.resolve() if candidate.exists() else candidate
        if resolved in seen:
            continue
        seen.add(resolved)
        if candidate.is_file():
            return candidate
    return None
