"""Plain-language gate decisions and observed warehouse changes."""

from __future__ import annotations

from sameout.config.presets import tolerance_label
from sameout.config.settings import Config
from sameout.engine.models import CheckResult, ColumnReport
from sameout.engine.report import format_change, numeric_impact, row_impact


def format_plain(result: CheckResult, cfg: Config, *, title: str = "sameout", verbose: bool = False) -> str:
    name = title if title and title != "sameout" else "query"
    limit = cfg.tolerance_phrase()
    if result.verdict == "identical":
        summary = f"PASS {name} — identical rows"
    elif result.verdict == "equivalent":
        summary = f"PASS {name} — rows differ, aggregate checks passed ({limit})"
    elif result.verdict == "inconclusive":
        summary = f"INCONCLUSIVE {name} — insufficient evidence for {limit}"
    elif result.verdict == "unverified":
        summary = f"UNVERIFIED {name}"
    else:
        policy = "exact match per key" if cfg.key else limit
        summary = f"FAIL {name} — result changed ({policy})"

    lines = [summary]
    if result.message:
        lines.append(result.message)
    lines.extend(row_impact(result.rows))
    for change in result.schema_changes:
        lines.append(f"Schema — {change.change} {change.column or ''}".rstrip())
    for finding in result.findings:
        if finding.code in {"row_mismatch", "within_tolerance", "inconclusive"}:
            continue
        label = finding.column or finding.code
        prefix = "FAIL" if finding.severity == "error" else "INFO"
        lines.append(f"{prefix} {label} — {finding.message}")
    for col in result.columns:
        if col.checked is not False:
            lines.extend(_column_changes(col, cfg))
    if verbose:
        lines.append("verbose:")
        for col in result.columns:
            scores = (("PSI", col.psi), ("KS", col.ks), ("JS", col.js), ("p_bh", col.ks_pvalue_bh))
            bits = [f"{label}={value:.4g}" for label, value in scores if value is not None]
            for metric, status in (("mean", col.mean_equiv), ("sum", col.sum_equiv)):
                if status:
                    bits.append(f"{metric}={status}")
                    detail = (col.equiv_detail or {}).get(metric, {})
                    if "ci_low" in detail:
                        bits.append(f"{detail['ci_level']:.0%} CI [{detail['ci_low']:.4g}, {detail['ci_high']:.4g}]")
                    elif "reason" in detail:
                        bits.append(detail["reason"])
            if bits:
                lines.append(f"  {col.name} " + " ".join(bits))
    return "\n".join(lines) + "\n"


def format_plain_markdown(result: CheckResult, cfg: Config, *, title: str, verbose: bool = False) -> str:
    body = format_plain(result, cfg, title=title, verbose=verbose).strip()
    return f"## {title}\n\n```text\n{body}\n```\n"


def _column_changes(col: ColumnReport, cfg: Config) -> list[str]:
    parts = []
    for metric, label in (
        ("total", "total"), ("mean", "mean"), ("min", "min"), ("max", "max"),
        ("distinct", "distinct"), ("null_rate", "NULL"), ("nonfinite_rate", "NaN/Inf"),
    ):
        old, new = getattr(col, f"old_{metric}"), getattr(col, f"new_{metric}")
        if old == new:
            continue
        _, before, after, delta = format_change(label, old, new, rate=metric.endswith("_rate"))
        parts.append(f"{label} {before} → {after} ({delta})")
    if col.max_category_share_delta:
        parts.append(f"largest category share gap {100 * col.max_category_share_delta:.4g}%")
    if col.ks:
        parts.append(f"largest cumulative share gap {col.ks:.3%}")
    if not cfg.key and cfg.mode == "statistical" and not cfg.is_ignore_drift(col.name):
        for label, status, margin in (
            ("mean", col.mean_equiv, col.margin_mean_rel_tol),
            ("total", col.sum_equiv, col.margin_sum_rel_tol),
        ):
            if status in {"inconclusive", "drifted"}:
                detail = (col.equiv_detail or {}).get("sum" if label == "total" else label, {})
                if "delta" in detail and abs(detail["diff"]) > detail["delta"]:
                    status = "outside tolerance"
                parts.append(f"{label} {status} at {tolerance_label(margin)}")
    impact = numeric_impact(col)
    if not parts and not impact:
        return []
    note = " (drift ignored)" if cfg.is_ignore_drift(col.name) else ""
    if parts:
        impact.insert(0, ", ".join(parts))
    return [f"{col.name}{note} — {impact[0]}", *(f"  {line}" for line in impact[1:])]
