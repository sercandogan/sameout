"""Aggregate-only numeric diagnostics over the two scoped comparison CTEs."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sameout.common.keys import Key, key_columns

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
    return f"""
SELECT 'numeric' AS kind, {label} AS column_name, 'wasserstein_1' AS metric,
       {d.varchar(distance)} AS value
FROM (
  SELECT COALESCE(LEAD(x) OVER (ORDER BY x) - x, 0) AS width,
         SUM(a) OVER (ORDER BY x ROWS UNBOUNDED PRECEDING) AS cum_a,
         SUM(b) OVER (ORDER BY x ROWS UNBOUNDED PRECEDING) AS cum_b,
         SUM(a) OVER () AS total_a, SUM(b) OVER () AS total_b
  FROM (
    SELECT x, SUM(a) AS a, SUM(b) AS b FROM (
      SELECT {x} AS x, 1 AS a, 0 AS b FROM sameout_old WHERE {finite}
      UNION ALL
      SELECT {x} AS x, 0 AS a, 1 AS b FROM sameout_new WHERE {finite}
    ) observations GROUP BY x
  ) support_points
) intervals"""


def paired_sql(d: Dialect, key: Key, name: str, kind: str) -> str:
    """Count each key group once. Only unique, complete pairs have a numeric delta."""
    keys = key_columns(key)
    aliases = [f"k{i}" for i in range(len(keys))]
    projection = ", ".join(f"{d.q(k)} AS {alias}" for k, alias in zip(keys, aliases, strict=True))
    complete = " AND ".join(f"{alias} IS NOT NULL" for alias in aliases)
    ident = d.q(name)
    value = d.difference_operand(ident, kind)
    if kind == "float":
        value = f"CASE WHEN {d.finite_numeric(ident)} THEN {value} END"
    # Count rows before discarding unusable values, so duplicates cannot become unique.
    deltas = f"""
SELECT CASE WHEN {complete} AND COUNT(*) = 2 AND SUM(is_new) = 1
            THEN MAX(CASE WHEN is_new = 1 THEN v END) - MAX(CASE WHEN is_new = 0 THEN v END)
       END AS change_value
FROM (
  SELECT {projection}, 0 AS is_new, {value} AS v FROM sameout_old
  UNION ALL
  SELECT {projection}, 1 AS is_new, {value} AS v FROM sameout_new
) observations GROUP BY {", ".join(aliases)}"""
    metrics = {
        "compared": "COUNT(change_value)",
        "excluded_groups": "COUNT(*) - COUNT(change_value)",
        "increased": "COUNT(CASE WHEN change_value > 0 THEN 1 END)",
        "decreased": "COUNT(CASE WHEN change_value < 0 THEN 1 END)",
        "largest_increase": "MAX(CASE WHEN change_value > 0 THEN change_value END)",
        "largest_decrease": "MIN(CASE WHEN change_value < 0 THEN change_value END)",
        "mean_delta": f"AVG({d.dbl('change_value')})",
        "mean_absolute_delta": f"AVG(ABS({d.dbl('change_value')}))",
        "std_delta": d.stddev(d.dbl("change_value")),
    }
    fields = ", ".join(f"{expression} AS {alias}" for alias, expression in metrics.items())
    rows = metric_rows(d, f"SELECT {fields} FROM ({deltas}) differences", list(metrics))
    label = d.literal(name)
    return f"SELECT 'paired' AS kind, {label} AS column_name, metric, value FROM ({rows}) pairs"
