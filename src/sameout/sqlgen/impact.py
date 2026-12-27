"""Aggregate-only numeric diagnostics over the two scoped comparison CTEs."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from sameout.common.keys import Key, key_columns
from sameout.sqlgen.template import render

if TYPE_CHECKING:
    from sameout.sqlgen.dialects.base import Dialect


def metric_rows(d: Dialect, aggregate: str, metrics: list[str]) -> str:
    """Unpivot a single aggregate row without repeating its warehouse scan."""
    labels = " UNION ALL ".join(f"SELECT '{label}' AS metric" for label in metrics)
    cases = " ".join(f"WHEN '{label}' THEN {d.varchar('a.' + label)}" for label in metrics)
    return f"SELECT m.metric, CASE m.metric {cases} END AS value FROM ({aggregate}) a CROSS JOIN ({labels}) m"


def wasserstein_sql(d: Dialect, name: str, kind: str) -> str:
    """Integrate |F_old - F_new| between successive distinct finite values."""
    ident = d.q(name)
    x = d.difference_operand(ident, kind)
    finite = d.finite_numeric(ident) if kind == "float" else f"{ident} IS NOT NULL"
    label = d.literal(name)
    left = d.dbl("cum_a") + " / NULLIF(total_a, 0)"
    right = d.dbl("cum_b") + " / NULLIF(total_b, 0)"
    distance = f"SUM({d.dbl('width')} * ABS({left} - {right}))"
    return render("wasserstein", label=label, distance=d.varchar(distance), x=x, finite=finite)


def paired_sql(d: Dialect, key: Key, name: str, kind: str) -> str:
    return paired_batch_sql(d, key, [(name, kind)])


def paired_batch_sql(d: Dialect, key: Key, columns: Sequence[tuple[str, str]]) -> str:
    """Group once per key and calculate per-measure finite pair deltas."""
    keys = key_columns(key)
    aliases = [f"k{i}" for i in range(len(keys))]
    projection = ", ".join(f"{d.q(k)} AS {alias}" for k, alias in zip(keys, aliases, strict=True))
    complete = " AND ".join(f"{alias} IS NOT NULL" for alias in aliases)
    inputs, deltas, fields = [], [], []
    labels: list[tuple[str, str, str]] = []
    for i, (name, kind) in enumerate(columns):
        ident = d.q(name)
        value = d.difference_operand(ident, kind)
        if kind == "float":
            value = f"CASE WHEN {d.finite_numeric(ident)} THEN {value} END"
        inputs.append(f"{value} AS v{i}")
        # Keep all rows until after grouping so NULLs cannot conceal duplicates.
        deltas.append(
            f"CASE WHEN {complete} AND COUNT(*) = 2 AND SUM(is_new) = 1 "
            f"THEN MAX(CASE WHEN is_new = 1 THEN v{i} END) - MAX(CASE WHEN is_new = 0 THEN v{i} END) END AS d{i}"
        )
        for metric, expression in _paired_metrics(d, f"d{i}").items():
            fields.append(f"{expression} AS m{len(labels)}")
            labels.append(("paired", name, metric))
    source = render(
        "paired",
        fields=", ".join(fields),
        deltas=", ".join(deltas),
        projection=projection,
        inputs=", ".join(inputs),
        aliases=", ".join(aliases),
    )
    return d.profile_rows_sql(None, source, labels)


def _paired_metrics(d: Dialect, delta: str) -> dict[str, str]:
    return {
        "compared": f"COUNT({delta})",
        "excluded_groups": f"COUNT(*) - COUNT({delta})",
        "increased": f"COUNT(CASE WHEN {delta} > 0 THEN 1 END)",
        "decreased": f"COUNT(CASE WHEN {delta} < 0 THEN 1 END)",
        "largest_increase": f"MAX(CASE WHEN {delta} > 0 THEN {delta} END)",
        "largest_decrease": f"MIN(CASE WHEN {delta} < 0 THEN {delta} END)",
        "mean_delta": f"AVG({d.dbl(delta)})",
        "mean_absolute_delta": f"AVG(ABS({d.dbl(delta)}))",
        "std_delta": d.stddev(d.dbl(delta)),
    }
