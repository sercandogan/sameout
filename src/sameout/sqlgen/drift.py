"""Default warehouse queries for numeric drift and categorical profiles."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from sameout.sqlgen.impact import metric_rows

if TYPE_CHECKING:
    from sameout.sqlgen.dialects.base import Dialect


def _bins(d: Dialect, name: str, edges: Sequence[float]) -> str:
    """Group finite observations once per side, retaining empty baseline bins."""
    ident = d.q(name)
    value = d.dbl(ident)
    bounds: list[float] = []
    for edge in edges:
        if not bounds or edge > bounds[-1]:
            bounds.append(float(edge))
    if len(bounds) == 1:
        # A constant baseline needs a second bin for all other finite values.
        bucket = f"CASE WHEN {value} = {bounds[0]} THEN 0 ELSE 1 END"
        count = 2
    else:
        count = len(bounds) - 1
        cases = " ".join(f"WHEN {value} <= {bound} THEN {i}" for i, bound in enumerate(bounds[1:]))
        bucket = f"CASE {cases} ELSE {count - 1} END"
    spine = " UNION ALL ".join(f"SELECT {i} AS bin" for i in range(count))
    finite = d.finite_numeric(ident)
    return f"""
SELECT spine.bin AS bin,
       COALESCE(o.cnt, 0) AS n_old, COALESCE(n.cnt, 0) AS n_new,
       SUM(COALESCE(o.cnt, 0)) OVER () AS tot_old,
       SUM(COALESCE(n.cnt, 0)) OVER () AS tot_new
FROM ({spine}) spine
LEFT JOIN (
  SELECT {bucket} AS bin, COUNT(*) AS cnt FROM sameout_old WHERE {finite} GROUP BY 1
) o ON o.bin = spine.bin
LEFT JOIN (
  SELECT {bucket} AS bin, COUNT(*) AS cnt FROM sameout_new WHERE {finite} GROUP BY 1
) n ON n.bin = spine.bin
"""


def numeric_drift_sql(d: Dialect, name: str, edges: Sequence[float]) -> str:
    if not edges:
        raise ValueError("numeric drift requires at least one baseline edge")
    counts = metric_rows(d, "SELECT MAX(tot_old) AS n_old, MAX(tot_new) AS n_new FROM sameout_bins", ["n_old", "n_new"])
    return f"""
SELECT kind, column_name, metric, value FROM (
  WITH sameout_bins AS ({_bins(d, name, edges)})
  {d.psi_sql(name, edges)}
  UNION ALL
  {d.ks_sql(name, edges)}
  UNION ALL
  SELECT 'numeric' AS kind, {d.literal(name)} AS column_name, metric, value FROM ({counts}) totals
) numeric_drift"""


def psi_sql(d: Dialect, name: str) -> str:
    def share(side: str) -> str:
        ratio = f"({d.dbl('n_' + side)} / {d.dbl('NULLIF(tot_' + side + ', 0)')})"
        return d.greatest(ratio, "0.000001")

    score = d.varchar(f"SUM((p_new - p_old) * {d.ln('p_new / p_old')})")
    return f"""
SELECT 'numeric' AS kind, {d.literal(name)} AS column_name, 'psi' AS metric, {score} AS value
FROM (
  SELECT {share("old")} AS p_old, {share("new")} AS p_new FROM sameout_bins
) shares"""


def ks_sql(d: Dialect, name: str) -> str:
    def cdf(side: str) -> str:
        total = d.dbl(f"NULLIF(tot_{side}, 0)")
        return f"SUM(n_{side}) OVER (ORDER BY bin ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) / {total}"

    score = d.varchar("MAX(ABS(cdf_old - cdf_new))")
    return f"""
SELECT 'numeric' AS kind, {d.literal(name)} AS column_name, 'ks' AS metric, {score} AS value
FROM (
  SELECT {cdf("old")} AS cdf_old, {cdf("new")} AS cdf_new FROM sameout_bins
) cumulative"""


def categorical_profile_sql(d: Dialect, side: str, name: str, topk: int) -> str:
    table = {"old": "sameout_old", "new": "sameout_new"}[side]
    ident = d.q(name)
    category = f"COALESCE({d.varchar(ident)}, '__NULL__')"
    return f"""
SELECT {d.literal(side)} AS side, 'topk' AS kind, {d.literal(name)} AS column_name,
       {d.varchar("bucket")} AS metric, {d.varchar("cnt")} AS value
FROM (
  SELECT {category} AS bucket, COUNT(*) AS cnt FROM {table}
  GROUP BY {ident} ORDER BY COUNT(*) DESC, {category} ASC LIMIT {max(1, int(topk))}
) topk_src"""


def categorical_counts_sql(d: Dialect, name: str, topk_values: Sequence[str]) -> str:
    category = f"COALESCE({d.varchar(d.q(name))}, '__NULL__')"
    if topk_values:
        listed = ", ".join(d.literal(v) for v in topk_values)
        bucket = f"CASE WHEN {category} IN ({listed}) THEN {category} ELSE '__OTHER__' END"
    else:
        bucket = category
    return "\nUNION ALL\n".join(
        f"""
SELECT 'categorical' AS kind, {d.literal(name)} AS column_name,
       {d.concat(d.literal(side + ":"), "bucket")} AS metric, {d.varchar("cnt")} AS value
FROM (
  SELECT {bucket} AS bucket, COUNT(*) AS cnt FROM sameout_{side} GROUP BY 1
) {side}_cat"""
        for side in ("old", "new")
    )
