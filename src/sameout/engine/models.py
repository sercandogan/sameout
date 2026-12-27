"""Structured check results."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import ConfigDict, Field, computed_field

from sameout.common.keys import Key
from sameout.common.model import FrozenModel, SameoutModel

Verdict = Literal["identical", "equivalent", "changed", "drifted", "inconclusive", "unverified"]
FindingSeverity = Literal["error", "info"]
SchemaChangeKind = Literal["added", "removed", "type", "order"]

EXIT_OK = 0
EXIT_CHANGED = 1
EXIT_USAGE = 2
EXIT_UNVERIFIED = 3


def exit_code_for(verdict: Verdict) -> int:
    if verdict in ("identical", "equivalent"):
        return EXIT_OK
    if verdict in ("changed", "drifted"):
        return EXIT_CHANGED
    return EXIT_UNVERIFIED


class Finding(FrozenModel):
    model_config = ConfigDict(extra="allow", frozen=True)

    code: str
    message: str
    severity: FindingSeverity = "error"
    column: str | None = None
    key: Key | None = None
    old_n: int | None = None
    new_n: int | None = None
    pct: float | None = None
    delta: float | None = None
    psi: float | None = None
    js: float | None = None
    ks: float | None = None
    ks_pvalue: float | None = None
    ks_pvalue_bh: float | None = None
    old_min: int | float | str | None = None
    old_max: int | float | str | None = None
    old_mean: int | float | str | None = None
    new_min: int | float | str | None = None
    new_max: int | float | str | None = None
    new_mean: int | float | str | None = None
    old_dup_keys: int | None = None
    new_dup_keys: int | None = None
    old_max_rows_per_key: int | None = None
    new_max_rows_per_key: int | None = None
    old_groups: int | None = None
    new_groups: int | None = None


class SchemaChange(FrozenModel):
    model_config = ConfigDict(extra="allow", frozen=True)

    change: SchemaChangeKind
    column: str | None = None
    old_type: str | None = None
    new_type: str | None = None
    old: list[str] | None = None
    new: list[str] | None = None


class QuantileChange(FrozenModel):
    old: float | None = None
    new: float | None = None
    delta: float | None = None


class PairedImpact(FrozenModel):
    compared: int
    excluded_groups: int
    increased: int
    decreased: int
    largest_increase: float | None = None
    largest_decrease: float | None = None
    mean_delta: float | None = None
    mean_absolute_delta: float | None = None
    ci_level: float | None = None
    ci_low: float | None = None
    ci_high: float | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def changed(self) -> int:
        return self.increased + self.decreased


class ColumnReport(FrozenModel):
    model_config = ConfigDict(extra="allow", frozen=True)

    name: str
    kind: str | None = None
    old_kind: str | None = None
    new_kind: str | None = None
    old_null_rate: float | None = None
    new_null_rate: float | None = None
    null_rate_delta: float | None = None
    old_distinct: int | float | None = None
    new_distinct: int | float | None = None
    max_category_share_delta: float | None = None
    old_nonfinite_rate: float | None = None
    new_nonfinite_rate: float | None = None
    nonfinite_rate_delta: float | None = None
    old_min: int | float | str | None = None
    new_min: int | float | str | None = None
    old_max: int | float | str | None = None
    new_max: int | float | str | None = None
    old_mean: int | float | str | None = None
    new_mean: int | float | str | None = None
    old_total: int | float | str | None = None
    new_total: int | float | str | None = None
    old_std: int | float | str | None = None
    new_std: int | float | str | None = None
    psi: float | None = None
    js: float | None = None
    ks: float | None = None
    ks_pvalue: float | None = None
    ks_pvalue_bh: float | None = None
    quantile_edges: list[float] | None = None
    quantiles: dict[str, QuantileChange] | None = None
    wasserstein_1: float | None = None
    paired: PairedImpact | None = None
    mean_equiv: str | None = None
    sum_equiv: str | None = None
    equiv_detail: dict[str, Any] | None = None
    checked: bool | None = None
    margin_mean_rel_tol: float | None = None
    margin_sum_rel_tol: float | None = None


class KeyMetrics(FrozenModel):
    name: Key
    old_groups: int
    new_groups: int
    old_dups: int
    new_dups: int
    old_max: int
    new_max: int


class RowMetrics(FrozenModel):
    old_only: int | None = None
    new_only: int | None = None
    sample_pct: float | None = None
    sample_by: Key | None = None
    old_n: int | None = None
    new_n: int | None = None
    old_checksum: list[str] | None = None
    new_checksum: list[str] | None = None

    def __bool__(self) -> bool:
        return any(value is not None for value in (self.old_n, self.new_n, self.old_checksum, self.new_checksum))

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)


class CheckResult(SameoutModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    verdict: Verdict
    rows: RowMetrics = Field(default_factory=RowMetrics)
    schema_changes: list[SchemaChange] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    columns: list[ColumnReport] = Field(default_factory=list)
    dialect: str = "duckdb"
    stages_run: list[int] = Field(default_factory=list)
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "columns": [_dump(column) for column in self.columns],
            "dialect": self.dialect,
            "findings": [_dump(finding) for finding in self.findings],
            "rows": self.rows.model_dump(exclude_none=True),
            "schema_changes": [_dump(change) for change in self.schema_changes],
            "stages_run": self.stages_run,
            "verdict": self.verdict,
        }
        if self.message:
            payload["message"] = self.message
        return payload

    @computed_field  # type: ignore[prop-decorator]
    @property
    def exit_code(self) -> int:
        return exit_code_for(self.verdict)


def _dump(model: FrozenModel) -> dict[str, Any]:
    return model.model_dump(exclude_none=True)
