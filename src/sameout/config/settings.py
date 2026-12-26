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
from sameout.config.presets import PRESET_TOLERANCE, Preset, tolerance_label

DEFAULT_CONFIG_NAME = "sameout.toml"

ComparisonMode = Literal["strict", "statistical"]
CheckAction = Literal["error", "info"]
OnInconclusive = Literal["error", "warn", "strict"]
FdrMode = Literal["bh", "none"]

_FORBIDDEN_TOML_SECTIONS = frozenset({"execution", "schema", "stats", "checks", "sameout"})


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
    psi_max: float = Field(default=0.1, ge=0)
    ks_max: float | None = Field(default=None, ge=0)
    js_max: float = Field(default=0.1, ge=0)
    float_decimals: int = 6
    topk: int = 20
    numeric_psi: float | None = Field(default=None, ge=0)
    categorical_psi: float | None = Field(default=None, ge=0)

    @property
    def numeric_psi_limit(self) -> float:
        return self.numeric_psi if self.numeric_psi is not None else self.psi_max

    @property
    def categorical_psi_limit(self) -> float:
        return self.categorical_psi if self.categorical_psi is not None else self.psi_max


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


class ColumnOverride(FrozenModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    tolerance: float | None = Field(default=None, gt=0)
    ignore: bool = False
    ignore_drift: bool = False


class ModelOverride(FrozenModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    preset: Preset | None = None
    tolerance: float | None = Field(default=None, gt=0)
    key: Key | None = None
    exclude_columns: list[str] | None = None
    ignore_drift: list[str] | None = None
    where: str | None = None
    sample: float | None = Field(default=None, gt=0, le=100)
    timeout_s: float | None = Field(default=None, gt=0)
    columns: dict[str, ColumnOverride] = Field(default_factory=dict)

    @field_validator("key", mode="before")
    @classmethod
    def empty_key_as_none(cls, value: Any) -> Any:
        return None if value == "" else value


class Config(FrozenModel):
    """User-facing config; engine knobs are derived from preset + tolerance."""

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    preset: Preset = "balanced"
    tolerance: float | None = Field(default=None, gt=0)
    key: Key | None = None
    require_key: bool = True
    exclude_columns: list[str] = Field(default_factory=list)
    ignore_drift: list[str] = Field(default_factory=list)
    where: str | None = None
    sample: float | None = Field(default=None, gt=0, le=100)
    timeout_s: float = Field(default=30.0, gt=0)
    allow_nondeterministic: bool = False
    models: dict[str, ModelOverride] = Field(default_factory=dict)
    snowflake: SnowflakeSettings = Field(default_factory=SnowflakeSettings)
    dbt: DbtSettings = Field(default_factory=DbtSettings)

    _mode: ComparisonMode = PrivateAttr(default="statistical")
    _stats: StatsSettings = PrivateAttr()
    _checks: StatisticalChecks = PrivateAttr()
    _schema_policy: SchemaPolicy = PrivateAttr()
    _column_contracts: dict[str, ColumnStatContract] = PrivateAttr(default_factory=dict)
    _ignore_drift_columns: set[str] = PrivateAttr(default_factory=set)
    _display_tolerance: float | None = PrivateAttr(default=None)

    @field_validator("key", mode="before")
    @classmethod
    def empty_key_as_none(cls, value: Any) -> Any:
        return None if value == "" else value

    @model_validator(mode="before")
    @classmethod
    def lift_legacy_mode(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        if "mode" in data and "preset" not in data:
            data = dict(data)
            data["preset"] = "exact" if data.pop("mode") == "strict" else "balanced"
        return data

    @model_validator(mode="after")
    def expand_preset(self) -> Config:
        self._apply_engine(self.preset, self.tolerance, list(self.ignore_drift), {})
        return self

    def _apply_engine(
        self,
        preset: Preset,
        tolerance: float | None,
        ignore_drift: list[str],
        columns: dict[str, ColumnOverride],
    ) -> None:
        rel = tolerance if tolerance is not None else PRESET_TOLERANCE[preset]
        mode: ComparisonMode = "strict" if preset == "exact" or rel is None else "statistical"
        if rel is None and tolerance is not None:
            rel = tolerance
            mode = "statistical"
        psi_cap = min(0.25, rel * 8) if rel else 0.05
        ks_cap = min(0.35, rel * 12) if rel else 0.15
        js_cap = min(0.25, rel * 6) if rel else 0.05
        margins = StatsMargins(
            row_count_pct=0.0 if rel is None else rel,
            mean_rel_tol=rel,
            sum_rel_tol=rel,
            null_rate_delta=0.0 if rel is None else rel,
            nonfinite_rate_delta=rel,
            psi_max=psi_cap,
            ks_max=ks_cap,
            js_max=js_cap,
        )
        stats = StatsSettings(margins=margins)
        checks = StatisticalChecks()
        contracts: dict[str, ColumnStatContract] = {}
        ignore_set = set(ignore_drift)
        for col, override in columns.items():
            if override.ignore_drift:
                ignore_set.add(col)
            col_tol = override.tolerance if override.tolerance is not None else rel
            action: CheckAction | None = "info" if override.ignore_drift else None
            contracts[col] = ColumnStatContract(
                ignore=override.ignore,
                action=action,
                mean_rel_tol=col_tol,
                sum_rel_tol=col_tol,
            )
        for col in ignore_set:
            if col not in contracts:
                contracts[col] = ColumnStatContract(action="info")
            elif contracts[col].action is None:
                contracts[col] = contracts[col].model_copy(update={"action": "info"})
        object.__setattr__(self, "_mode", mode)
        object.__setattr__(self, "_stats", stats)
        object.__setattr__(self, "_checks", checks)
        object.__setattr__(self, "_schema_policy", SchemaPolicy())
        object.__setattr__(self, "_column_contracts", contracts)
        object.__setattr__(self, "_ignore_drift_columns", ignore_set)
        object.__setattr__(self, "_display_tolerance", rel)

    @property
    def mode(self) -> ComparisonMode:
        return self._mode

    @property
    def schema_policy(self) -> SchemaPolicy:
        return self._schema_policy

    @property
    def stats(self) -> StatsSettings:
        return self._stats

    @property
    def checks(self) -> StatisticalChecks:
        return self._checks

    @property
    def display_tolerance(self) -> float | None:
        return self._display_tolerance

    def tolerance_phrase(self) -> str:
        return tolerance_label(self._display_tolerance)

    @property
    def effective_timeout_s(self) -> float:
        return self.timeout_s

    @property
    def effective_sample(self) -> float | None:
        return self.sample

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

    def column_contracts(self) -> dict[str, ColumnStatContract]:
        return self._column_contracts

    def is_ignore_drift(self, column: str) -> bool:
        return column in self._ignore_drift_columns

    def for_model(
        self,
        path: str | Path,
        *,
        key: Key | None = None,
        mode: ComparisonMode | None = None,
        preset: Preset | None = None,
        tolerance: float | None = None,
        where: str | None = None,
        sample: float | None = None,
        exclude_columns: list[str] | None = None,
        timeout_s: float | None = None,
    ) -> Config:
        stem = Path(path).stem
        model = self.models.get(stem)
        merged = self.model_copy(deep=True)
        updates: dict[str, Any] = {}
        if model is not None:
            for field in ("preset", "tolerance", "key", "where", "sample", "timeout_s"):
                val = getattr(model, field)
                if val is not None:
                    updates[field] = val
            if model.exclude_columns is not None:
                updates["exclude_columns"] = model.exclude_columns
            if model.ignore_drift is not None:
                updates["ignore_drift"] = model.ignore_drift
            if model.key is not None:
                updates["require_key"] = True
        if key is not None:
            updates["key"] = key
            updates["require_key"] = True
        if preset is not None:
            updates["preset"] = preset
        if tolerance is not None:
            updates["tolerance"] = tolerance
        if mode == "strict":
            updates["preset"] = "exact"
        elif mode == "statistical" and "preset" not in updates:
            updates.setdefault("preset", "balanced")
        if where is not None:
            updates["where"] = where
        if sample is not None:
            updates["sample"] = sample
        if exclude_columns is not None:
            updates["exclude_columns"] = exclude_columns
        if timeout_s is not None:
            updates["timeout_s"] = timeout_s
        if updates:
            merged = self.model_copy(update=updates)
        ignore = list(merged.ignore_drift)
        columns = dict(model.columns) if model else {}
        if model and model.ignore_drift:
            ignore.extend(model.ignore_drift)
        merged._apply_engine(
            merged.preset,
            merged.tolerance,
            ignore,
            columns,
        )
        if model and model.columns:
            contracts = dict(merged._column_contracts)
            for col, override in model.columns.items():
                if override.ignore:
                    contracts[col] = ColumnStatContract(ignore=True)
                elif override.ignore_drift:
                    contracts[col] = contracts.get(col, ColumnStatContract()).model_copy(update={"action": "info"})
                if override.tolerance is not None:
                    contracts[col] = contracts.get(col, ColumnStatContract()).model_copy(
                        update={"mean_rel_tol": override.tolerance, "sum_rel_tol": override.tolerance}
                    )
            object.__setattr__(merged, "_column_contracts", contracts)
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
        preset: Preset | None = None,
        tolerance: float | None = None,
    ) -> Config:
        updates: dict[str, Any] = {}
        if allow_nondeterministic is not None:
            updates["allow_nondeterministic"] = allow_nondeterministic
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
        if preset is not None:
            updates["preset"] = preset
        if tolerance is not None:
            updates["tolerance"] = tolerance
        cfg = self.model_copy(update=updates) if updates else self.model_copy(deep=True)
        if float_decimals is not None:
            margins = cfg.stats.margins.model_copy(update={"float_decimals": float_decimals})
            object.__setattr__(cfg, "_stats", cfg.stats.model_copy(update={"margins": margins}))
        cfg._apply_engine(cfg.preset, cfg.tolerance, list(cfg.ignore_drift), {})
        return cfg

    @classmethod
    def for_test(cls, **kwargs: Any) -> Config:
        """Build a config with direct engine overrides (unit tests only)."""
        mode = kwargs.pop("mode", None)
        preset: Preset = kwargs.pop("preset", "balanced")
        if mode == "strict":
            preset = "exact"
        elif mode == "statistical":
            preset = "balanced"
        fields = set(cls.model_fields)
        cfg = cls.model_validate({k: v for k, v in kwargs.items() if k in fields} | {"preset": preset})
        margin_map = {
            "row_count_pct": kwargs.get("row_count_pct"),
            "psi_max": kwargs.get("psi"),
            "js_max": kwargs.get("js"),
            "numeric_psi": kwargs.get("numeric_psi"),
            "categorical_psi": kwargs.get("categorical_psi"),
            "null_rate_delta": kwargs.get("null_rate_delta"),
            "nonfinite_rate_delta": kwargs.get("nonfinite_rate_delta"),
            "mean_rel_tol": kwargs.get("mean_rel_tol"),
            "float_decimals": kwargs.get("float_decimals"),
        }
        if kwargs.get("null_rate_delta") is not None and "nonfinite_rate_delta" not in kwargs:
            margin_map["nonfinite_rate_delta"] = None
        margin_updates: dict[str, Any] = {}
        key_map = {
            "row_count_pct": "row_count_pct",
            "psi_max": "psi",
            "js_max": "js",
            "numeric_psi": "numeric_psi",
            "categorical_psi": "categorical_psi",
            "null_rate_delta": "null_rate_delta",
            "nonfinite_rate_delta": "nonfinite_rate_delta",
            "mean_rel_tol": "mean_rel_tol",
            "float_decimals": "float_decimals",
        }
        for field, kw in key_map.items():
            if kw in kwargs:
                margin_updates[field] = margin_map[field]
        if "null_rate_delta" in kwargs and "nonfinite_rate_delta" not in kwargs:
            margin_updates["nonfinite_rate_delta"] = None
        margins = cfg.stats.margins.model_copy(update=margin_updates)
        object.__setattr__(cfg, "_stats", cfg.stats.model_copy(update={"margins": margins}))
        if "checks" in kwargs and isinstance(kwargs["checks"], StatisticalChecks):
            object.__setattr__(cfg, "_checks", kwargs["checks"])
        if kwargs.get("min_rows") is not None:
            object.__setattr__(cfg, "_stats", cfg.stats.model_copy(update={"min_rows": int(kwargs["min_rows"])}))
        schema = kwargs.get("schema_policy", kwargs.get("schema"))
        if isinstance(schema, SchemaPolicy):
            object.__setattr__(cfg, "_schema_policy", schema)
        if mode is not None:
            object.__setattr__(cfg, "_mode", mode)
        return cfg


def starter_toml(*, dbt: bool) -> str:
    lines = [
        '# sameout — SQL result equivalence (defaults to preset = "balanced", ±0.5%)',
        'preset = "balanced"',
        "",
        "# Optional: pin a natural key for row-level checks",
        '# key = "order_id"',
        "",
        "# Optional: per-model overrides",
        "# [models.fct_orders]",
        '# preset = "tight"',
        '# key = "order_id"',
        '# where = "status = \'paid\'"',
        '# sample = 10',
        '# ignore_drift = ["legacy_status"]',
        "",
        "# [models.fct_orders.columns.amount]",
        "# tolerance = 0.001",
        "# ignore_drift = true",
        "",
    ]
    if dbt:
        lines.extend(
            [
                "[dbt]",
                '# profile = "sameout"',
                '# target = "dev"',
                "",
            ]
        )
    lines.append("# Connection details: use profiles.yml or [snowflake] (see docs).")
    return "\n".join(lines) + "\n"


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
    for section in _FORBIDDEN_TOML_SECTIONS:
        if section in data:
            if section == "sameout":
                msg = "remove the [sameout] table and use root-level keys"
            else:
                msg = f'remove [{section}] and use preset = "exact"|"tight"|"balanced"|"loose" instead'
            raise UsageError(f"sameout.toml uses deprecated [{section}]; {msg}")
    payload = _normalize_toml_root(data)
    try:
        return Config.model_validate(payload)
    except ValidationError as exc:
        raise UsageError(_format_config_error(exc)) from exc


def _normalize_toml_root(data: dict[str, Any]) -> dict[str, Any]:
    snowflake_section = data.get("snowflake") or {}
    dbt_section = data.get("dbt") or {}
    if not isinstance(snowflake_section, dict):
        raise UsageError("config [snowflake] must be a table")
    if not isinstance(dbt_section, dict):
        raise UsageError("config [dbt] must be a table")
    payload = {k: v for k, v in data.items() if k not in {"models", "snowflake", "dbt"}}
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
        if "columns" in entry and isinstance(entry["columns"], dict):
            entry["columns"] = dict(entry["columns"])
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
