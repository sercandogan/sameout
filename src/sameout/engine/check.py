"""Three-stage SQL pushdown equivalence engine."""

from __future__ import annotations

from decimal import Decimal
from math import sqrt
from statistics import NormalDist
from typing import Any

from sameout.adapters.base import Adapter
from sameout.common.errors import UnverifiedError, UsageError
from sameout.common.keys import Key, key_columns
from sameout.config.settings import Config
from sameout.engine.checks import apply_bh_ks, enrich_equivalence_columns, evaluate
from sameout.engine.execution import comparison_inputs
from sameout.engine.models import (
    CheckResult,
    ColumnReport,
    Finding,
    KeyMetrics,
    PairedImpact,
    QuantileChange,
    RowMetrics,
    SchemaChange,
)
from sameout.engine.stats import (
    categorical_psi,
    collapse_edges,
    jensen_shannon,
    ks_pvalue,
)
from sameout.sqlgen.compile import REPORT_QUANTILES, apply_query_scope, compile_stage1, compile_stage2, compile_stage3
from sameout.sqlgen.dialects import classify_type, is_categorical_kind, is_numeric_kind
from sameout.sqlgen.safety import guard_sql, strip_sql


def check_equivalence(
    old_sql: str,
    new_sql: str,
    adapter: Adapter,
    config: Config | None = None,
    *,
    analysis: bool = False,
) -> CheckResult:
    cfg = config or Config(preset="exact")
    dialect = adapter.dialect
    sample = cfg.effective_sample
    old_sql = apply_query_scope(old_sql, dialect=dialect, where=cfg.where)
    new_sql = apply_query_scope(new_sql, dialect=dialect, where=cfg.where)
    try:
        old_tree = guard_sql(old_sql, dialect, allow_nondeterministic=cfg.allow_nondeterministic)
        new_tree = guard_sql(new_sql, dialect, allow_nondeterministic=cfg.allow_nondeterministic)
    except UnverifiedError as exc:
        return CheckResult(verdict="unverified", dialect=dialect, message=str(exc))

    old_schema = adapter.describe(strip_sql(old_sql))
    new_schema = adapter.describe(strip_sql(new_sql))
    schema_changes = _schema_diff(old_schema, new_schema)
    old_cols = [(name, classify_type(typ)) for name, typ in old_schema]
    new_cols = [(name, classify_type(typ)) for name, typ in new_schema]

    old_names = {name for name, _ in old_schema}
    new_names = {name for name, _ in new_schema}
    key = cfg.key
    if key:
        resolved = []
        for name in key_columns(key):
            column = _resolve_output_key(name, old_names, new_names, dialect)
            if column is None:
                if cfg.require_key:
                    raise UsageError(f"key column {name!r} is missing from query output")
                key = None
                break
            resolved.append(column)
        else:
            if len(set(resolved)) != len(resolved):
                raise UsageError("key columns must resolve to distinct output columns")
            key = resolved[0] if len(resolved) == 1 else tuple(resolved)

    sample_by = None
    if sample is not None:
        source = cfg.sample_by or key
        if not source:
            raise UsageError("sampling requires --sample-by or --key with stable output columns")
        sample_names = []
        for name in key_columns(source):
            column = _resolve_output_key(name, old_names, new_names, dialect)
            if column is None:
                raise UsageError(f"sampling column {name!r} is missing from query output")
            sample_names.append(column)
        sample_by = tuple(sample_names)
        old_sql = apply_query_scope(old_sql, dialect=dialect, sample=sample, sample_by=sample_by)
        new_sql = apply_query_scope(new_sql, dialect=dialect, sample=sample, sample_by=sample_by)

    policy = cfg.schema_policy
    changed_types = {c.column for c in schema_changes if c.change == "type"}
    keys = key_columns(key) if key else ()
    allowed = {
        "type": policy.allow_type_changes and changed_types.isdisjoint(keys),
        "added": policy.allow_added_columns,
        "removed": policy.allow_removed_columns,
        "order": policy.allow_reordered_columns,
    }
    # The string encoder casts both sides in SQL without parsing or rounding.
    excluded = set(cfg.exclude_columns)
    columns = [
        (name, "string" if name in changed_types else kind)
        for name, kind in old_cols
        if name in new_names and name not in excluded and not _column_ignored(cfg, name)
    ]
    if not columns or any(not allowed.get(c.change, False) for c in schema_changes):
        return CheckResult(
            verdict="changed",
            dialect=dialect,
            schema_changes=schema_changes,
            findings=[
                Finding(
                    code="schema",
                    message="output schema differs",
                    severity="error",
                )
            ],
            columns=_column_stub(old_cols, new_cols),
            stages_run=[],
            rows=RowMetrics(),
        )

    names = [name for name, _ in columns] + list(keys)
    with comparison_inputs(adapter, cfg.execution, old_sql, new_sql, (old_tree, new_tree), names) as inputs:
        return _compare_stages(
            *inputs, adapter, cfg, columns, key, schema_changes, sample_by, analysis=analysis
        )


def _compare_stages(
    old_sql: str,
    new_sql: str,
    adapter: Adapter,
    cfg: Config,
    columns: list[tuple[str, str]],
    key: Key | None,
    schema_changes: list[SchemaChange],
    sample_by: Key | None,
    *,
    analysis: bool,
) -> CheckResult:
    dialect = adapter.dialect
    sample = cfg.effective_sample
    stage1_sql = compile_stage1(
        old_sql,
        new_sql,
        columns,
        dialect=dialect,
        float_decimals=cfg.float_decimals,
        key=key,
    )
    stage1 = adapter.execute(stage1_sql)
    if not stage1:
        raise UnverifiedError("stage 1 returned no metrics")
    s1 = stage1[0]
    checksum = ("sum1", "sum2", "xor1", "xor2")
    rows = RowMetrics(
        old_only=_as_int(s1["old_only"]) if "old_only" in s1 else None,
        new_only=_as_int(s1["new_only"]) if "new_only" in s1 else None,
        sample_pct=sample,
        sample_by=sample_by,
        old_n=_as_int(s1.get("old_n")),
        new_n=_as_int(s1.get("new_n")),
        old_checksum=[str(s1.get(f"old_{part}")) for part in checksum],
        new_checksum=[str(s1.get(f"new_{part}")) for part in checksum],
    )
    metric = "keyed_mismatches" if key else "row_mismatches"
    if sample is not None and rows.old_n == rows.new_n == 0:
        return CheckResult(
            verdict="inconclusive", dialect=dialect, rows=rows, stages_run=[1],
            message="Empty sample. Increase the sample percentage or compare all rows.",
        )
    if _as_int(s1.get(metric)) == 0:
        return CheckResult(
            verdict="equivalent" if schema_changes else "identical",
            dialect=dialect,
            rows=rows,
            schema_changes=schema_changes,
            findings=[],
            columns=[ColumnReport(kind=kind, name=name) for name, kind in columns],
            stages_run=[1],
        )

    strict = key is not None or cfg.mode == "strict"
    mismatch = Finding(
        code="keyed_mismatch" if key else "row_mismatch",
        key=key,
        message=f"rows differ for key {key!r} after numeric rounding" if key else "normalized rows differ",
        severity="error" if strict else "info",
    )

    stages = [1]
    try:
        stage2_sql = compile_stage2(
            old_sql,
            new_sql,
            columns,
            dialect=dialect,
            key=key,
            topk=cfg.topk,
            include_totals=True,
        )
        profile_rows = adapter.execute(stage2_sql)
        stages.append(2)
        profile = _parse_stage2(profile_rows)
        edges = _baseline_edges(profile, columns)
        topk_values = _baseline_topk(profile, columns)

        stage3_sql = compile_stage3(
            old_sql,
            new_sql,
            columns,
            dialect=dialect,
            edges=edges,
            topk_values=topk_values,
            key=key,
        )
        drift_rows = adapter.execute(stage3_sql)
        stages.append(3)
        drift = _parse_stage3(drift_rows)
    except UnverifiedError as exc:
        if not strict:
            raise
        return CheckResult(
            verdict="unverified" if analysis else "changed",
            dialect=dialect,
            schema_changes=schema_changes,
            findings=[mismatch],
            rows=rows,
            stages_run=stages,
            message=f"Diagnostic queries incomplete: {exc}",
        )

    reports = _column_reports(columns, profile, drift, edges, cfg)
    reports = enrich_equivalence_columns(reports, cfg, rows=rows)
    reports = apply_bh_ks(reports, cfg)
    key_metrics = _key_metrics(profile, key) if key else None
    verdict, findings = evaluate(mismatch, rows, reports, key_metrics, cfg)
    return CheckResult(
        verdict=verdict,
        dialect=dialect,
        rows=rows,
        schema_changes=schema_changes,
        findings=findings,
        columns=reports,
        stages_run=stages,
    )


def _column_reports(
    columns: list[tuple[str, str]],
    profile: dict[tuple[str, str, str, str], Any],
    drift: dict[tuple[str, str, str], Any],
    edges: dict[str, list[float]],
    cfg: Config,
) -> list[ColumnReport]:
    """Build the same aggregate reports regardless of which checks block the run."""
    reports: list[ColumnReport] = []
    for name, kind in columns:
        values: dict[str, Any] = {}
        for side in ("old", "new"):
            values[f"{side}_distinct"] = _metric(profile, side, "column", name, "n_distinct")
            if is_numeric_kind(kind):
                for stat in ("min", "max", "mean", "std", "total"):
                    values[f"{side}_{stat}"] = _metric(profile, side, "column", name, stat)

        rates = ("null_rate", "nonfinite_rate") if kind == "float" else ("null_rate",)
        for rate in rates:
            old = _metric(profile, "old", "column", name, rate)
            new = _metric(profile, "new", "column", name, rate)
            values[f"old_{rate}"] = old
            values[f"new_{rate}"] = new
            if old is not None and new is not None:
                values[f"{rate}_delta"] = abs(new - old)

        if is_numeric_kind(kind):
            quantiles = {}
            for label, metric in REPORT_QUANTILES.items():
                before = _as_float(profile.get(("old", "quantile", name, metric)))
                after = _as_float(profile.get(("new", "quantile", name, metric)))
                delta = after - before if before is not None and after is not None else None
                quantiles[label] = QuantileChange(old=before, new=after, delta=delta)
            values["quantiles"] = quantiles
            values["wasserstein_1"] = _as_float(drift.get(("numeric", name, "wasserstein_1")))
            if ("paired", name, "compared") in drift:
                values["paired"] = _paired_impact(drift, name, cfg)
            psi = _as_float(drift.get(("numeric", name, "psi")))
            ks = _as_float(drift.get(("numeric", name, "ks")))
            n_old = _as_int(drift.get(("numeric", name, "n_old"), 0))
            n_new = _as_int(drift.get(("numeric", name, "n_new"), 0))
            p_value = ks_pvalue(ks or 0.0, n_old, n_new)
            values.update(psi=psi, ks=ks, ks_pvalue=p_value, quantile_edges=edges.get(name, []))
        elif is_categorical_kind(kind):
            old_counts, new_counts = _cat_counts(drift, name)
            values["psi"] = categorical_psi(old_counts, new_counts)
            values["js"] = jensen_shannon(old_counts, new_counts)
            old_total, new_total = sum(old_counts.values()), sum(new_counts.values())
            if old_total and new_total:
                values["max_category_share_delta"] = max(
                    abs(old_counts.get(k, 0) / old_total - new_counts.get(k, 0) / new_total)
                    for k in old_counts.keys() | new_counts.keys()
                )
        reports.append(ColumnReport(name=name, kind=kind, **values))

    return reports


def _paired_impact(drift: dict[tuple[str, str, str], Any], name: str, cfg: Config) -> PairedImpact:
    def number(metric: str) -> float | None:
        return _as_float(drift.get(("paired", name, metric)))

    def count(metric: str) -> int:
        return _as_int(drift.get(("paired", name, metric)))

    n = count("compared")
    mean = number("mean_delta")
    std = number("std_delta")
    level = low = high = None
    # A sampled cluster may contain multiple records. Avoid an independent-pair
    # interval when sampling by a different grain.
    if n >= cfg.stats.min_rows and std is not None and mean is not None and cfg.effective_sample is None:
        level = cfg.stats.confidence
        half_width = NormalDist().inv_cdf((1 + level) / 2) * std / sqrt(n)
        low, high = mean - half_width, mean + half_width
    return PairedImpact(
        compared=n, excluded_groups=count("excluded_groups"), increased=count("increased"),
        decreased=count("decreased"), largest_increase=number("largest_increase"),
        largest_decrease=number("largest_decrease"), mean_delta=mean,
        mean_absolute_delta=number("mean_absolute_delta"), ci_level=level, ci_low=low, ci_high=high,
    )


def _resolve_output_key(
    key: str,
    old_names: set[str],
    new_names: set[str],
    dialect: str,
) -> str | None:
    if key in old_names and key in new_names:
        return key
    if dialect != "snowflake":
        return None
    old_map = {name.lower(): name for name in old_names}
    new_map = {name.lower(): name for name in new_names}
    folded = key.lower()
    if folded in old_map and folded in new_map and old_map[folded] == new_map[folded]:
        return old_map[folded]
    return None


def _schema_diff(
    old_schema: list[tuple[str, str]], new_schema: list[tuple[str, str]]
) -> list[SchemaChange]:
    changes: list[SchemaChange] = []
    old_map = {name: typ for name, typ in old_schema}
    new_map = {name: typ for name, typ in new_schema}
    for name, typ in old_schema:
        if name not in new_map:
            changes.append(SchemaChange(change="removed", column=name, old_type=typ))
        elif classify_type(typ) != classify_type(new_map[name]):
            changes.append(
                SchemaChange(
                    change="type",
                    column=name,
                    new_type=new_map[name],
                    old_type=typ,
                )
            )
    for name, typ in new_schema:
        if name not in old_map:
            changes.append(SchemaChange(change="added", column=name, new_type=typ))
    old_names = [n for n in old_map if n in new_map]
    new_names = [n for n in new_map if n in old_map]
    if old_names != new_names:
        changes.append(SchemaChange(change="order", new=new_names, old=old_names))
    changes.sort(key=lambda change: (change.change, change.column or ""))
    return changes


def _column_stub(
    old_cols: list[tuple[str, str]], new_cols: list[tuple[str, str]]
) -> list[ColumnReport]:
    names = sorted({n for n, _ in old_cols} | {n for n, _ in new_cols})
    old_map = dict(old_cols)
    new_map = dict(new_cols)
    return [
        ColumnReport(
            name=name,
            new_kind=new_map.get(name),
            old_kind=old_map.get(name),
        )
        for name in names
    ]


def _as_int(value: Any, default: int | None = None) -> int:
    if value is None:
        if default is not None:
            return default
        raise UnverifiedError("expected integer metric")
    return int(value)


def _as_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    return float(value)


def _parse_stage2(rows: list[dict[str, Any]]) -> dict[tuple[str, str, str, str], Any]:
    parsed: dict[tuple[str, str, str, str], Any] = {}
    for row in rows:
        key = (
            str(row.get("side", "")),
            str(row.get("kind", "")),
            str(row.get("column_name", "")),
            str(row.get("metric", "")),
        )
        parsed[key] = row.get("value")
    return parsed


def _metric(
    profile: dict[tuple[str, str, str, str], Any],
    side: str,
    kind: str,
    column: str,
    metric: str,
) -> Any:
    value = profile.get((side, kind, column, metric))
    if value is None or value == "":
        return None
    try:
        if metric in {
            "n",
            "nulls",
            "n_distinct",
            "n_groups",
            "n_dup_keys",
            "max_rows_per_key",
        }:
            return int(Decimal(str(value)))
        if metric in {"min", "max", "mean", "total"}:
            exact = Decimal(str(value))
            if exact == exact.to_integral_value():
                return int(exact)
            # Preserve significant digits in JSON when a float cannot represent them.
            if Decimal(str(float(exact))) != exact:
                return str(exact)
        return float(value)
    except (TypeError, ValueError):
        return value


def _baseline_edges(
    profile: dict[tuple[str, str, str, str], Any], columns: list[tuple[str, str]]
) -> dict[str, list[float]]:
    edges: dict[str, list[float]] = {}
    for name, kind in columns:
        if not is_numeric_kind(kind):
            continue
        values: list[float] = []
        for i in range(11):
            raw = profile.get(("old", "quantile", name, f"q{i}"))
            if raw is None or raw == "":
                continue
            number = float(raw)
            if number != number or number in {float("inf"), float("-inf")}:
                continue
            values.append(number)
        collapsed = collapse_edges(values)
        if collapsed:
            edges[name] = collapsed
    return edges


def _baseline_topk(
    profile: dict[tuple[str, str, str, str], Any], columns: list[tuple[str, str]]
) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for name, kind in columns:
        if not is_categorical_kind(kind):
            continue
        items: list[tuple[int, str]] = []
        for (side, knd, column, metric), value in profile.items():
            if side == "old" and knd == "topk" and column == name:
                items.append((int(float(value)), metric))
        items.sort(key=lambda t: (-t[0], t[1]))
        out[name] = [metric for _, metric in items]
    return out


def _parse_stage3(rows: list[dict[str, Any]]) -> dict[tuple[str, str, str], Any]:
    parsed: dict[tuple[str, str, str], Any] = {}
    for row in rows:
        parsed[(str(row.get("kind")), str(row.get("column_name")), str(row.get("metric")))] = row.get(
            "value"
        )
    return parsed


def _cat_counts(
    drift: dict[tuple[str, str, str], Any], column: str
) -> tuple[dict[str, float], dict[str, float]]:
    old_counts: dict[str, float] = {}
    new_counts: dict[str, float] = {}
    for (kind, col, metric), value in drift.items():
        if kind != "categorical" or col != column:
            continue
        if metric.startswith("old:"):
            old_counts[metric[4:]] = float(value)
        elif metric.startswith("new:"):
            new_counts[metric[4:]] = float(value)
    return old_counts, new_counts


def _column_ignored(cfg: Config, name: str) -> bool:
    contract = cfg.column_contracts().get(name)
    return bool(contract and contract.ignore)


def _key_metrics(profile: dict[tuple[str, str, str, str], Any], key: Key) -> KeyMetrics:
    label = ", ".join(key_columns(key))
    return KeyMetrics(
        name=key,
        old_groups=_metric(profile, "old", "key", label, "n_groups") or 0,
        new_groups=_metric(profile, "new", "key", label, "n_groups") or 0,
        old_dups=_metric(profile, "old", "key", label, "n_dup_keys") or 0,
        new_dups=_metric(profile, "new", "key", label, "n_dup_keys") or 0,
        old_max=_metric(profile, "old", "key", label, "max_rows_per_key") or 0,
        new_max=_metric(profile, "new", "key", label, "max_rows_per_key") or 0,
    )
