"""Pure comparisons over warehouse aggregates. Each check returns at most one finding."""

from __future__ import annotations

from decimal import Decimal, localcontext
from typing import Literal

from sameout.config.settings import CheckAction, Config
from sameout.engine.models import ColumnReport, Finding, KeyMetrics, RowMetrics, Verdict
from sameout.engine.stats import (
    EquivalenceStatus,
    benjamini_hochberg,
    tost_mean_rel_equivalence,
    tost_sum_rel_equivalence,
)
from sameout.sqlgen.dialects import is_categorical_kind, is_numeric_kind


def row_count(rows: RowMetrics, cfg: Config) -> Finding | None:
    if rows.old_n is None or rows.new_n is None:
        return None
    delta = abs(rows.new_n - rows.old_n) / max(rows.old_n, 1)
    if delta <= cfg.row_count_pct:
        return None
    return Finding(
        code="row_count",
        message="row count changed beyond tolerance",
        old_n=rows.old_n,
        new_n=rows.new_n,
        pct=delta,
    )


def null_rate(column: ColumnReport, cfg: Config, *, limit: float | None = None) -> Finding | None:
    bound = cfg.null_rate_delta if limit is None else limit
    if column.null_rate_delta is None or column.null_rate_delta <= bound:
        return None
    return Finding(
        code="null_rate",
        column=column.name,
        delta=column.null_rate_delta,
        message="null rate changed beyond tolerance",
    )


def nonfinite_rate(column: ColumnReport, cfg: Config) -> Finding | None:
    limit = cfg.null_rate_delta if cfg.nonfinite_rate_delta is None else cfg.nonfinite_rate_delta
    if column.nonfinite_rate_delta is None or column.nonfinite_rate_delta <= limit:
        return None
    return Finding(
        code="nonfinite_rate",
        column=column.name,
        delta=column.nonfinite_rate_delta,
        message="NaN/Inf rate changed beyond tolerance",
    )


def _profile_shifted(column: ColumnReport, decimals: int) -> bool:
    pairs = (
        (column.old_min, column.new_min),
        (column.old_max, column.new_max),
        (column.old_mean, column.new_mean),
    )
    with localcontext() as ctx:
        ctx.prec = max(80, 40 + decimals)
        for old, new in pairs:
            if old is None or new is None:
                if old != new:
                    return True
            elif round(Decimal(str(old)), decimals) != round(Decimal(str(new)), decimals):
                return True
    return False


def numeric_drift(column: ColumnReport, cfg: Config) -> Finding | None:
    if not is_numeric_kind(column.kind or ""):
        return None
    margins = cfg.stats.margins
    limit = margins.numeric_psi_limit
    shifted = _profile_shifted(column, cfg.float_decimals)
    ks_bad = margins.ks_max is not None and column.ks is not None and column.ks > margins.ks_max
    psi_bad = column.psi is not None and column.psi >= limit
    # A small sample may be inconclusive for inference even though its observed
    # change already breaches the business limit. Keep the two signals separate.
    observed_excess = any(
        abs(detail["diff"]) > detail["delta"]
        for detail in (column.equiv_detail or {}).values()
        if "delta" in detail
    )
    tol_bad = observed_excess or "drifted" in (column.mean_equiv, column.sum_equiv)
    if not (shifted or psi_bad or ks_bad or tol_bad):
        return None
    # Statistical significance alone does not measure practical impact.
    if ks_bad or psi_bad:
        message = "numeric distribution exceeded its limit"
    elif observed_excess:
        message = "observed mean or total exceeded its tolerance"
    elif tol_bad:
        message = "mean or total failed the equivalence test"
    else:
        message = "numeric min/max/mean changed"
    diagnostic = shifted and column.mean_equiv is not None and not (ks_bad or psi_bad or tol_bad)
    return Finding(
        code="numeric_drift",
        column=column.name,
        message=message,
        severity="info" if diagnostic else "error",
        old_min=column.old_min if shifted else None,
        new_min=column.new_min if shifted else None,
        old_max=column.old_max if shifted else None,
        new_max=column.new_max if shifted else None,
        old_mean=column.old_mean if shifted else None,
        new_mean=column.new_mean if shifted else None,
        psi=column.psi,
        ks=column.ks,
        ks_pvalue=column.ks_pvalue,
        ks_pvalue_bh=column.ks_pvalue_bh,
    )


def categorical_drift(column: ColumnReport, cfg: Config) -> Finding | None:
    if not is_categorical_kind(column.kind or ""):
        return None
    psi_limit = cfg.stats.margins.categorical_psi_limit
    js_limit = cfg.stats.margins.js_max
    if (column.psi is None or column.psi < psi_limit) and (column.js is None or column.js < js_limit):
        return None
    return Finding(
        code="categorical_drift",
        column=column.name,
        message="categorical distribution drifted",
        psi=column.psi,
        js=column.js,
    )


def fanout(key: KeyMetrics) -> Finding | None:
    if key.new_max <= key.old_max and key.new_dups <= key.old_dups:
        return None
    return Finding(
        code="fanout",
        key=key.name,
        message="join fan-out or duplicate keys increased",
        old_dup_keys=key.old_dups,
        new_dup_keys=key.new_dups,
        old_max_rows_per_key=key.old_max,
        new_max_rows_per_key=key.new_max,
    )


def key_groups(key: KeyMetrics) -> Finding | None:
    if key.old_groups == key.new_groups:
        return None
    return Finding(
        code="key_groups",
        key=key.name,
        message="distinct key groups changed",
        old_groups=key.old_groups,
        new_groups=key.new_groups,
    )


def enrich_equivalence_columns(
    columns: list[ColumnReport],
    cfg: Config,
    *,
    rows: RowMetrics,
) -> list[ColumnReport]:
    contracts = cfg.column_contracts()
    out: list[ColumnReport] = []
    n_old = rows.old_n or 0
    n_new = rows.new_n or 0
    margins = cfg.stats.margins
    for column in columns:
        contract = contracts.get(column.name)
        if contract and contract.ignore:
            out.append(column.model_copy(update={"checked": False}))
            continue
        updates: dict[str, object] = {"checked": True}
        mean_tol = margins.mean_rel_tol
        sum_tol = margins.sum_rel_tol
        if contract:
            if contract.mean_rel_tol is not None:
                mean_tol = contract.mean_rel_tol
            if contract.sum_rel_tol is not None:
                sum_tol = contract.sum_rel_tol
        # A diagnostic-only size change also changes the total at a fixed mean.
        if n_old != n_new and cfg.checks.row_count == "info":
            sum_tol = None
        updates["margin_mean_rel_tol"] = mean_tol
        updates["margin_sum_rel_tol"] = sum_tol
        # Keyed results use the matched differences and the exact row verdict.
        if cfg.key is None and is_numeric_kind(column.kind or "") and (mean_tol is not None or sum_tol is not None):
            detail: dict[str, object] = {}
            std_old = _as_float(column.old_std)
            std_new = _as_float(column.new_std)
            n_old_col = _finite_n(n_old, column.old_null_rate, column.old_nonfinite_rate)
            n_new_col = _finite_n(n_new, column.new_null_rate, column.new_nonfinite_rate)
            mean_status: EquivalenceStatus | None = None
            sum_status: EquivalenceStatus | None = None
            if mean_tol is not None and column.old_mean is not None and column.new_mean is not None:
                mean_status, mean_meta = tost_mean_rel_equivalence(
                    mean_old=float(column.old_mean),
                    mean_new=float(column.new_mean),
                    std_old=std_old,
                    std_new=std_new,
                    n_old=n_old_col,
                    n_new=n_new_col,
                    rel_tol=mean_tol,
                    alpha=cfg.alpha,
                    min_rows=cfg.stats.min_rows,
                    allow_observed_match=rows.sample_pct is None and column.old_mean == column.new_mean,
                )
                detail["mean"] = mean_meta
                updates["mean_equiv"] = mean_status
            if sum_tol is not None and column.old_total is not None and column.new_total is not None:
                sum_status, sum_meta = tost_sum_rel_equivalence(
                    sum_old=float(column.old_total),
                    sum_new=float(column.new_total),
                    std_old=std_old,
                    std_new=std_new,
                    n_old=n_old_col,
                    n_new=n_new_col,
                    rel_tol=sum_tol,
                    alpha=cfg.alpha,
                    min_rows=cfg.stats.min_rows,
                    allow_observed_match=rows.sample_pct is None and column.old_total == column.new_total,
                )
                detail["sum"] = sum_meta
                updates["sum_equiv"] = sum_status
            if detail:
                updates["equiv_detail"] = detail
        out.append(column.model_copy(update=updates))
    return out


def equivalence_blockers(
    columns: list[ColumnReport],
    cfg: Config,
) -> list[tuple[str, str, str]]:
    """Return (column, aspect, status) tuples that block a statistical pass."""
    contracts = cfg.column_contracts()
    margins = cfg.stats.margins
    blockers: list[tuple[str, str, str]] = []
    for column in columns:
        contract = contracts.get(column.name)
        if contract and (contract.ignore or contract.action == "info"):
            continue
        if cfg.is_ignore_drift(column.name):
            continue
        if not is_numeric_kind(column.kind or ""):
            continue
        mean_tol = margins.mean_rel_tol
        sum_tol = margins.sum_rel_tol
        if contract:
            if contract.mean_rel_tol is not None:
                mean_tol = contract.mean_rel_tol
            if contract.sum_rel_tol is not None:
                sum_tol = contract.sum_rel_tol
        if mean_tol is not None:
            if column.mean_equiv == "drifted":
                blockers.append((column.name, "mean", "drifted"))
            elif column.mean_equiv == "inconclusive":
                blockers.append((column.name, "mean", "inconclusive"))
            elif column.mean_equiv is None and _profile_shifted(column, cfg.float_decimals):
                blockers.append((column.name, "mean", "profile"))
        if sum_tol is not None:
            if column.sum_equiv == "drifted":
                blockers.append((column.name, "sum", "drifted"))
            elif column.sum_equiv == "inconclusive":
                blockers.append((column.name, "sum", "inconclusive"))
    return blockers


def evaluate(
    mismatch: Finding, rows: RowMetrics, columns: list[ColumnReport], key: KeyMetrics | None, cfg: Config
) -> tuple[Verdict, list[Finding]]:
    """Statistical comparisons may prove equivalence within configured margins."""
    actions = cfg.checks
    findings = [mismatch]
    strict = mismatch.severity == "error"

    def add(
        finding: Finding | None,
        action: CheckAction | Literal["off"],
        *,
        column: str | None = None,
    ) -> None:
        if finding is None or action == "off":
            return
        if finding.code in {"numeric_drift", "categorical_drift"} and cfg.is_ignore_drift(column or ""):
            action = "info"
        severity = (
            "info"
            if strict or action == "info" or finding.severity == "info"
            else action
        )
        findings.append(finding.model_copy(update={"severity": severity}))

    add(row_count(rows, cfg), actions.row_count)
    if key is not None:
        add(fanout(key), actions.fanout)
        add(key_groups(key), actions.key_groups)
    for column in columns:
        contract = cfg.column_contracts().get(column.name)
        if contract and contract.ignore:
            continue
        null_limit = contract.null_rate_delta if contract and contract.null_rate_delta is not None else None
        add(null_rate(column, cfg, limit=null_limit), actions.null_rate, column=column.name)
        add(nonfinite_rate(column, cfg), actions.nonfinite_rate, column=column.name)
        add(numeric_drift(column, cfg), actions.numeric_drift, column=column.name)
        add(categorical_drift(column, cfg), actions.categorical_drift, column=column.name)

    blockers = equivalence_blockers(columns, cfg)
    inconclusive = [b for b in blockers if b[2] == "inconclusive"]
    drifted_equiv = [b for b in blockers if b[2] in {"drifted", "profile"}]

    findings.sort(key=lambda f: (f.code, f.column or "", f.message))
    if any(f.severity == "error" for f in findings):
        if strict:
            return "changed", findings
        return "drifted", findings
    if inconclusive and cfg.mode == "statistical":
        policy = cfg.stats.on_inconclusive
        note = Finding(
            code="inconclusive",
            message="too few rows or wide variance to prove equivalence within margins",
            severity="info" if policy == "warn" else "error",
        )
        findings.append(note)
        if policy == "strict":
            return "drifted", findings
        if policy == "error":
            return "inconclusive", findings
        return "inconclusive", findings
    if drifted_equiv and cfg.mode == "statistical":
        return "drifted", findings
    if strict:
        return "changed", findings
    if blockers and cfg.mode == "statistical":
        return "drifted", findings
    findings.append(
        Finding(
            code="within_tolerance",
            message="normalized rows differ and aggregate checks passed",
            severity="info",
        )
    )
    return "equivalent", findings


def apply_bh_ks(columns: list[ColumnReport], cfg: Config) -> list[ColumnReport]:
    if cfg.stats.fdr != "bh":
        return columns
    indices: list[int] = []
    p_values: list[float] = []
    for i, column in enumerate(columns):
        if column.ks_pvalue is not None:
            indices.append(i)
            p_values.append(column.ks_pvalue)
    if not indices:
        return columns
    adjusted = benjamini_hochberg(p_values)
    out = list(columns)
    for index, p_bh in zip(indices, adjusted, strict=True):
        column = out[index]
        out[index] = column.model_copy(update={"ks_pvalue_bh": p_bh})
    return out


def _finite_n(row_n: int, null_rate: float | None, nonfinite_rate: float | None) -> int:
    return max(0, round(row_n * (1.0 - (null_rate or 0) - (nonfinite_rate or 0))))


def _as_float(value: int | float | str | None) -> float | None:
    if value is None or value == "":
        return None
    return float(value)
