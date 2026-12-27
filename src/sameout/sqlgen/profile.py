"""Consolidate scalar metrics into one aggregate row per side and one per key grouping."""

from collections.abc import Sequence

from sameout.sqlgen.dialects import Dialect, is_numeric_kind


def profile_sql(
    d: Dialect,
    side: str,
    columns: Sequence[tuple[str, str]],
    keys: Sequence[str],
    quantiles: Sequence[float],
    *,
    include_totals: bool,
    include_summary: bool,
) -> str:
    table = f"sameout_{side}"
    fields: list[str] = []
    labels: list[tuple[str, str, str]] = []

    def add(kind: str, column: str, metric: str, expr: str) -> None:
        fields.append(f"{expr} AS m{len(labels)}")
        labels.append((kind, column, metric))

    if include_summary:
        add("table", "", "n", "COUNT(*)")
    for name, kind in columns:
        ident = d.q(name)
        nulls = f"COUNT(*) - COUNT({ident})"
        add("column", name, "nulls", nulls)
        add("column", name, "n_distinct", f"COUNT(DISTINCT {ident})")
        add("column", name, "null_rate", _rate(d, nulls))
        if not is_numeric_kind(kind):
            continue
        value = ident
        if kind == "float":
            value = f"CASE WHEN {d.finite_numeric(ident)} THEN {ident} END"
            add("column", name, "nonfinite_rate", _rate(d, f"COUNT({ident}) - COUNT({value})"))
        if include_totals and name not in keys:
            add("column", name, "total", f"SUM({value})")
        add("column", name, "min", f"MIN({value})")
        add("column", name, "max", f"MAX({value})")
        add("column", name, "mean", f"AVG({d.dbl(value)})")
        add("column", name, "std", d.stddev(d.dbl(value)))
        for i, quantile in enumerate(quantiles):
            add("quantile", name, f"q{i}", d.quantile_expr(value, quantile, i))

    source = f"(SELECT {', '.join(fields)} FROM {table} AS input_rows) scalar_metrics"
    if keys and include_summary:
        fields.clear()
        label = ", ".join(keys)
        add("key", label, "n_groups", "COUNT(*)")
        add("key", label, "n_dup_keys", "COUNT(CASE WHEN cnt > 1 THEN 1 END)")
        add("key", label, "max_rows_per_key", "COALESCE(MAX(cnt), 0)")
        group_by = ", ".join(d.q(key) for key in keys)
        source += (
            f" CROSS JOIN (SELECT {', '.join(fields)} FROM "
            f"(SELECT COUNT(*) AS cnt FROM {table} GROUP BY {group_by}) counts_by_key) key_metrics"
        )
    return d.profile_rows_sql(side, source, labels)


def _rate(d: Dialect, count: str) -> str:
    return f"COALESCE({d.dbl(count)} / NULLIF(COUNT(*), 0), 0)"
