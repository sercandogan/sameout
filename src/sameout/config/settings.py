"""sameout.toml configuration."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import ConfigDict, Field, PrivateAttr, ValidationError, field_validator, model_validator

from sameout.adapters.snowflake import SnowflakeSettings
from sameout.common.errors import UsageError
from sameout.common.keys import Key
from sameout.common.model import FrozenModel

DEFAULT_CONFIG_NAME = "sameout.toml"

ComparisonMode = Literal["strict", "statistical"]
CheckAction = Literal["error", "info"]
OnInconclusive = Literal["error", "warn", "strict"]
FdrMode = Literal["bh", "none"]

_LEGACY_MARGIN_KEYS = (
    "row_count_pct",
    "psi",
    "null_rate_delta",
    "nonfinite_rate_delta",
    "numeric_psi",
    "categorical_psi",
    "js",
    "float_decimals",
    "topk",
    "mean_rel_tol",
    "sum_rel_tol",
    "psi_max",
    "ks_max",
    "js_max",
)


class DbtSettings(FrozenModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    project_dir: str | None = None
    manifest: str | None = None
    base_manifest: str | None = None
    schema_name: str | None = Field(default=None, alias="schema")
    compile: bool = False
    profile: str | None = None
    target: str | None = None
    profiles_dir: str | None = None

    @field_validator(
        "project_dir",
        "manifest",
        "base_manifest",
        "schema_name",
        "profile",
        "target",
        "profiles_dir",
        mode="before",
    )
    @classmethod
    def empty_as_none(cls, value: Any) -> Any:
        if value is None or value == "":
            return None
        return value


class StatisticalChecks(FrozenModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    row_count: CheckAction = "error"
    null_rate: CheckAction = "error"
    nonfinite_rate: CheckAction = "error"
    numeric_drift: CheckAction = "error"
    categorical_drift: CheckAction = "error"
    fanout: Literal["info", "off"] = "info"
    key_groups: Literal["info", "off"] = "info"
    equivalence: CheckAction = "error"


class SchemaPolicy(FrozenModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    allow_added_columns: bool = False
    allow_type_changes: bool = False
    allow_removed_columns: bool = False
    allow_reordered_columns: bool = False


class StatsMargins(FrozenModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    row_count_pct: float = 0.0
    mean_rel_tol: float | None = Field(default=None, gt=0)
    sum_rel_tol: float | None = Field(default=None, gt=0)
    null_rate_delta: float = 0.0
    nonfinite_rate_delta: float | None = Field(default=None, ge=0, le=1)
    psi_max: float = Field(default=0.1, ge=0, alias="psi")
    ks_max: float | None = Field(default=None, ge=0)
    js_max: float = Field(default=0.1, ge=0, alias="js")
    float_decimals: int = 6
    topk: int = 20

    # Legacy separate PSI caps; folded into psi_max when set explicitly.
    numeric_psi: float | None = Field(default=None, ge=0)
    categorical_psi: float | None = Field(default=None, ge=0)

    @property
    def numeric_psi_limit(self) -> float:
        if self.numeric_psi is not None:
            return self.numeric_psi
        return self.psi_max

    @property
    def categorical_psi_limit(self) -> float:
        if self.categorical_psi is not None:
            return self.categorical_psi
        return self.psi_max


class StatsSettings(FrozenModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    confidence: float = Field(default=0.95, gt=0, lt=1)
    fdr: FdrMode = "bh"
    min_rows: int = Field(default=100, ge=1)
    on_inconclusive: OnInconclusive = "error"
    margins: StatsMargins = Field(default_factory=StatsMargins)

    @property
    def alpha(self) -> float:
        return 1.0 - self.confidence


class ExecutionSettings(FrozenModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    timeout_s: float = Field(default=30.0, gt=0)
    allow_nondeterministic: bool = False
    sample: float | None = Field(default=None, gt=0, le=100)


class ColumnStatContract(FrozenModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    ignore: bool = False
    action: CheckAction | None = None
    mean_rel_tol: float | None = Field(default=None, gt=0)
    sum_rel_tol: float | None = Field(default=None, gt=0)
    null_rate_delta: float | None = Field(default=None, ge=0)
    psi_max: float | None = Field(default=None, ge=0)
    ks_max: float | None = Field(default=None, ge=0)
    js_max: float | None = Field(default=None, ge=0)


class ModelOverride(FrozenModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: ComparisonMode | None = None
    key: Key | None = None
    exclude_columns: list[str] | None = None
    where: str | None = None
    sample: float | None = Field(default=None, gt=0, le=100)
    timeout_s: float | None = Field(default=None, gt=0)
    schema_policy: SchemaPolicy | None = Field(default=None, alias="schema")
    stats: StatsSettings | None = None
    checks: StatisticalChecks | None = None
    columns: dict[str, ColumnStatContract] = Field(default_factory=dict)

    @field_validator("key", mode="before")
    @classmethod
    def empty_key_as_none(cls, value: Any) -> Any:
        return None if value == "" else value

class Config(FrozenModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    mode: ComparisonMode = "strict"
    key: Key | None = None
    require_key: bool = True
    exclude_columns: list[str] = Field(default_factory=list)
    where: str | None = None
    sample: float | None = Field(default=None, gt=0, le=100)
    timeout_s: float | None = Field(default=None, gt=0)

    execution: ExecutionSettings = Field(default_factory=ExecutionSettings)
    schema_policy: SchemaPolicy = Field(default_factory=SchemaPolicy, alias="schema")
    stats: StatsSettings = Field(default_factory=StatsSettings)
    checks: StatisticalChecks = Field(default_factory=StatisticalChecks)
    models: dict[str, ModelOverride] = Field(default_factory=dict)
    snowflake: SnowflakeSettings = Field(default_factory=SnowflakeSettings)
    dbt: DbtSettings = Field(default_factory=DbtSettings)

    @field_validator("key", mode="before")
    @classmethod
    def empty_key_as_none(cls, value: Any) -> Any:
        return None if value == "" else value

    @model_validator(mode="before")
    @classmethod
    def lift_legacy_constructor_fields(cls, data: Any) -> Any:
        """Accept flat kwargs in tests (row_count_pct=...) by nesting them under stats.margins."""
        if not isinstance(data, dict):
            return data
        margin_updates: dict[str, Any] = {}
        for key in _LEGACY_MARGIN_KEYS:
            if key in data:
                margin_updates[key] = data.pop(key)
        if "alpha" in data:
            confidence = 1.0 - float(data.pop("alpha"))
            stats = dict(data.get("stats") or {})
            stats.setdefault("confidence", confidence)
            data["stats"] = stats
        if "schema_policy" in data:
            data["schema"] = data.pop("schema_policy")
        if "allow_nondeterministic" in data:
            execution = dict(data.get("execution") or {})
            execution["allow_nondeterministic"] = data.pop("allow_nondeterministic")
            data["execution"] = execution
        if margin_updates:
            stats = dict(data.get("stats") or {})
            margins = dict(stats.get("margins") or {})
            margins.update(margin_updates)
            stats["margins"] = margins
            data["stats"] = stats
        return data

    @property
    def allow_nondeterministic(self) -> bool:
        return self.execution.allow_nondeterministic

    @property
    def effective_timeout_s(self) -> float:
        return self.timeout_s if self.timeout_s is not None else self.execution.timeout_s

    @property
    def effective_sample(self) -> float | None:
        return self.sample if self.sample is not None else self.execution.sample

    @property
    def float_decimals(self) -> int:
        return self.stats.margins.float_decimals

    @property
    def topk(self) -> int:
        return self.stats.margins.topk

    @property
    def row_count_pct(self) -> float:
        return self.stats.margins.row_count_pct

    @property
    def null_rate_delta(self) -> float:
        return self.stats.margins.null_rate_delta

    @property
    def nonfinite_rate_delta(self) -> float | None:
        return self.stats.margins.nonfinite_rate_delta

    @property
    def psi(self) -> float:
        return self.stats.margins.psi_max

    @property
    def js(self) -> float:
        return self.stats.margins.js_max

    @property
    def numeric_psi(self) -> float | None:
        return self.stats.margins.numeric_psi

    @property
    def categorical_psi(self) -> float | None:
        return self.stats.margins.categorical_psi

    @property
    def alpha(self) -> float:
        return self.stats.alpha

    _column_contracts: dict[str, ColumnStatContract] = PrivateAttr(default_factory=dict)

    def column_contracts(self) -> dict[str, ColumnStatContract]:
        return self._column_contracts

    def for_model(
        self,
        path: str | Path,
        *,
        key: Key | None = None,
        mode: ComparisonMode | None = None,
        where: str | None = None,
        sample: float | None = None,
        exclude_columns: list[str] | None = None,
        timeout_s: float | None = None,
    ) -> Config:
        """Apply model overrides, then CLI overrides."""
        stem = Path(path).stem
        model = self.models.get(stem)
        base = self.model_copy(deep=True)
        if model is None:
            updates: dict[str, Any] = {}
        else:
            updates = model.model_dump(exclude_unset=True, exclude={"columns"})
            if model.schema_policy is not None:
                updates["schema_policy"] = _merge_schema(self.schema_policy, model.schema_policy)
            if model.stats is not None:
                updates["stats"] = _merge_stats(self.stats, model.stats)
            if model.checks is not None:
                updates["checks"] = _merge_checks(self.checks, model.checks)
            if model.columns:
                merged = base.model_copy(update=updates)
                object.__setattr__(merged, "_column_contracts", dict(model.columns))
                return merged

        if key is not None:
            updates["key"] = key
            updates["require_key"] = True
        if mode is not None:
            updates["mode"] = mode
        if where is not None:
            updates["where"] = where
        if sample is not None:
            updates["sample"] = sample
        if exclude_columns is not None:
            updates["exclude_columns"] = exclude_columns
        if timeout_s is not None:
            updates["timeout_s"] = timeout_s
        if "key" in updates:
            updates["require_key"] = True
        if not updates:
            return base
        merged = base.model_copy(update=updates)
        if model and model.columns:
            object.__setattr__(merged, "_column_contracts", dict(model.columns))
        return merged

    def merged(
        self,
        *,
        key: Key | None = None,
        allow_nondeterministic: bool | None = None,
        float_decimals: int | None = None,
        require_key: bool | None = None,
        timeout_s: float | None = None,
        where: str | None = None,
        sample: float | None = None,
        exclude_columns: list[str] | None = None,
    ) -> Config:
        updates: dict[str, Any] = {}
        execution = self.execution.model_copy()
        stats = self.stats.model_copy(deep=True)
        exec_changed = False
        stats_changed = False
        if allow_nondeterministic is not None:
            execution = execution.model_copy(update={"allow_nondeterministic": allow_nondeterministic})
            exec_changed = True
        if timeout_s is not None:
            updates["timeout_s"] = timeout_s
        if key is not None:
            updates["key"] = key
        if require_key is not None:
            updates["require_key"] = require_key
        if where is not None:
            updates["where"] = where
        if sample is not None:
            updates["sample"] = sample
        if exclude_columns is not None:
            updates["exclude_columns"] = exclude_columns
        if float_decimals is not None:
            stats = stats.model_copy(
                update={"margins": stats.margins.model_copy(update={"float_decimals": float_decimals})}
            )
            stats_changed = True
        if exec_changed:
            updates["execution"] = execution
        if stats_changed:
            updates["stats"] = stats
        return self.model_copy(update=updates) if updates else self


def _merge_schema(base: SchemaPolicy, override: SchemaPolicy) -> SchemaPolicy:
    return base.model_copy(update=override.model_dump(exclude_unset=True))


def _merge_checks(base: StatisticalChecks, override: StatisticalChecks) -> StatisticalChecks:
    return base.model_copy(update=override.model_dump(exclude_unset=True))


def _merge_stats(base: StatsSettings, override: StatsSettings) -> StatsSettings:
    updates = override.model_dump(exclude_unset=True, exclude={"margins"})
    margins = base.margins.model_copy()
    if override.margins is not None:
        margins = margins.model_copy(update=override.margins.model_dump(exclude_unset=True))
    return base.model_copy(update={**updates, "margins": margins})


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
    if "sameout" in data:
        raise UsageError(
            "sameout.toml must use a root-level layout; remove the [sameout] table "
            "and move its keys to the file root"
        )
    payload = _normalize_toml_root(data)
    try:
        return Config.model_validate(payload)
    except ValidationError as exc:
        raise UsageError(_format_config_error(exc)) from exc


def _normalize_toml_root(data: dict[str, Any]) -> dict[str, Any]:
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

    reserved = {
        "execution",
        "schema",
        "stats",
        "checks",
        "models",
        "snowflake",
        "dbt",
    }
    payload: dict[str, Any] = {}
    margins: dict[str, Any] = {}
    stats: dict[str, Any] = dict(data.get("stats") or {})
    execution: dict[str, Any] = dict(data.get("execution") or {})

    for key, value in data.items():
        if key in reserved:
            continue
        if key in _LEGACY_MARGIN_KEYS:
            margins[key] = value
            continue
        if key == "allow_nondeterministic":
            execution["allow_nondeterministic"] = value
            continue
        if key == "timeout_s":
            execution.setdefault("timeout_s", value)
            payload["timeout_s"] = value
            continue
        payload[key] = value

    if margins:
        merged_margins = dict(stats.get("margins") or {})
        merged_margins.update(margins)
        stats["margins"] = merged_margins
    if stats:
        payload["stats"] = stats
    if execution:
        payload["execution"] = execution
    if "schema" in data:
        payload["schema"] = data["schema"]
    if "checks" in data:
        payload["checks"] = data["checks"]
    if "models" in data:
        payload["models"] = _normalize_models_table(data["models"])
    payload["snowflake"] = snowflake_section
    payload["dbt"] = dbt_section
    return payload


def _normalize_models_table(models: Any) -> dict[str, Any]:
    if not isinstance(models, dict):
        raise UsageError("config [models] must be a table")
    out: dict[str, Any] = {}
    for name, model in models.items():
        if not isinstance(model, dict):
            raise UsageError(f"config [models.{name}] must be a table")
        entry = dict(model)
        margins: dict[str, Any] = {}
        for key in _LEGACY_MARGIN_KEYS:
            if key in entry:
                margins[key] = entry.pop(key)
        if margins:
            stats = dict(entry.get("stats") or {})
            merged_margins = dict(stats.get("margins") or {})
            merged_margins.update(margins)
            stats["margins"] = merged_margins
            entry["stats"] = stats
        if "columns" in entry and isinstance(entry["columns"], dict):
            entry["columns"] = {
                col: contract if isinstance(contract, dict) else contract
                for col, contract in entry["columns"].items()
            }
        out[name] = entry
    return out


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
