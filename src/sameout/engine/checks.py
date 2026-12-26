"""Pure comparisons over warehouse aggregates. Each check returns at most one finding."""

from decimal import Decimal, localcontext
from typing import Literal

from sameout.config.settings import CheckAction, Config
from sameout.engine.models import ColumnReport, Finding, KeyMetrics, RowMetrics, Verdict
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


def null_rate(column: ColumnReport, cfg: Config) -> Finding | None:
    if column.null_rate_delta is None or column.null_rate_delta <= cfg.null_rate_delta:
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
    limit = cfg.psi if cfg.numeric_psi is None else cfg.numeric_psi
    shifted = _profile_shifted(column, cfg.float_decimals)
    if not shifted and (column.psi is None or column.psi < limit):
        return None
    return Finding(
        code="numeric_drift",
        column=column.name,
        message="numeric min/max/mean changed" if shifted else "numeric distribution drifted",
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
    limit = cfg.psi if cfg.categorical_psi is None else cfg.categorical_psi
    if (column.psi is None or column.psi < limit) and (column.js is None or column.js < cfg.js):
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


def evaluate(
    mismatch: Finding, rows: RowMetrics, columns: list[ColumnReport], key: KeyMetrics | None, cfg: Config
) -> tuple[Verdict, list[Finding]]:
    """Only statistical comparisons delegate the verdict to profile checks."""
    actions = cfg.checks
    findings = [mismatch]

    def add(finding: Finding | None, action: CheckAction | Literal["off"]) -> None:
        if finding is None or action == "off":
            return
        severity = "info" if mismatch.severity == "error" else action
        findings.append(finding.model_copy(update={"severity": severity}))

    add(row_count(rows, cfg), actions.row_count)
    if key is not None:
        add(fanout(key), actions.fanout)
        add(key_groups(key), actions.key_groups)
    for column in columns:
        add(null_rate(column, cfg), actions.null_rate)
        add(nonfinite_rate(column, cfg), actions.nonfinite_rate)
        add(numeric_drift(column, cfg), actions.numeric_drift)
        add(categorical_drift(column, cfg), actions.categorical_drift)

    findings.sort(key=lambda f: (f.code, f.column or "", f.message))
    if any(f.severity == "error" for f in findings):
        return "changed", findings
    findings.append(
        Finding(
            code="within_tolerance",
            message="rows differ but all blocking statistical checks passed",
            severity="info",
        )
    )
    return "equivalent", findings
