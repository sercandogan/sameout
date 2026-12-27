"""Default warehouse queries for numeric drift and categorical profiles."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from sameout.sqlgen.impact import metric_rows
from sameout.sqlgen.template import render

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
    return render("bins", spine=spine, bucket=bucket, finite=finite)


def numeric_drift_sql(d: Dialect, name: str, edges: Sequence[float]) -> str:
    if not edges:
        raise ValueError("numeric drift requires at least one baseline edge")
    counts = metric_rows(d, "SELECT MAX(tot_old) AS n_old, MAX(tot_new) AS n_new FROM sameout_bins", ["n_old", "n_new"])
    return render(
        "numeric_drift",
        bins=_bins(d, name, edges),
        psi=d.psi_sql(name, edges),
        ks=d.ks_sql(name, edges),
        label=d.literal(name),
        counts=counts,
    )


def psi_sql(d: Dialect, name: str) -> str:
    def share(side: str) -> str:
        ratio = f"({d.dbl('n_' + side)} / {d.dbl('NULLIF(tot_' + side + ', 0)')})"
        return d.greatest(ratio, "0.000001")

    score = d.varchar(f"SUM((p_new - p_old) * {d.ln('p_new / p_old')})")
    return render("psi", label=d.literal(name), score=score, old_share=share("old"), new_share=share("new"))


def ks_sql(d: Dialect, name: str) -> str:
    def cdf(side: str) -> str:
        total = d.dbl(f"NULLIF(tot_{side}, 0)")
        return f"SUM(n_{side}) OVER (ORDER BY bin ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) / {total}"

    score = d.varchar("MAX(ABS(cdf_old - cdf_new))")
    return render("ks", label=d.literal(name), score=score, old_cdf=cdf("old"), new_cdf=cdf("new"))


def categorical_profile_sql(d: Dialect, side: str, name: str, topk: int) -> str:
    table = {"old": "sameout_old", "new": "sameout_new"}[side]
    ident = d.q(name)
    category = f"COALESCE({d.varchar(ident)}, '__NULL__')"
    return render(
        "categorical_profile",
        side=d.literal(side),
        label=d.literal(name),
        bucket=d.varchar("bucket"),
        count=d.varchar("cnt"),
        category=category,
        table=table,
        ident=ident,
        limit=str(max(1, int(topk))),
    )


def categorical_counts_sql(d: Dialect, name: str, topk_values: Sequence[str]) -> str:
    category = f"COALESCE({d.varchar(d.q(name))}, '__NULL__')"
    if topk_values:
        listed = ", ".join(d.literal(v) for v in topk_values)
        bucket = f"CASE WHEN {category} IN ({listed}) THEN {category} ELSE '__OTHER__' END"
    else:
        bucket = category
    return "\nUNION ALL\n".join(
        render(
            "categorical_counts",
            label=d.literal(name),
            metric=d.concat(d.literal(side + ":"), "bucket"),
            count=d.varchar("cnt"),
            bucket=bucket,
            side=side,
        )
        for side in ("old", "new")
    )
