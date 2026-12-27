"""Text and Markdown summaries."""

from __future__ import annotations

from decimal import Decimal, localcontext
from typing import Any

from sameout.common.canonical import dumps
from sameout.common.keys import key_columns
from sameout.engine.models import CheckResult, ColumnReport, Finding, RowMetrics, SchemaChange


def format_json(result: CheckResult | dict[str, Any]) -> str:
    payload = result.to_dict() if isinstance(result, CheckResult) else result
    return dumps(payload)


def row_impact(rows: RowMetrics) -> list[str]:
    lines = []
    if rows.sample_pct is not None and rows.sample_by:
        names = ", ".join(key_columns(rows.sample_by))
        lines.append(f"Sample only — {rows.sample_pct:g}% of groups by {names}")
    if rows.old_n is not None and rows.new_n is not None:
        lines.append(f"{rows.old_n} rows → {rows.new_n} rows (delta={rows.new_n - rows.old_n:+d})")
        if rows.old_only or rows.new_only:
            old_share = f" ({100 * rows.old_only / rows.old_n:.4g}%)" if rows.old_n and rows.old_only else ""
            new_share = f" ({100 * rows.new_only / rows.new_n:.4g}%)" if rows.new_n and rows.new_only else ""
            lines.append(f"Unmatched rows — {rows.old_only} old-only{old_share}, {rows.new_only} new-only{new_share}")
    return lines


def format_text(result: CheckResult) -> str:
    rows = result.rows
    lines = [
        f"verdict: {result.verdict}",
        f"dialect: {result.dialect}",
    ]
    if result.message:
        lines.append(f"message: {result.message}")
    lines.extend(row_impact(rows))
    if result.schema_changes:
        lines.append("schema_changes:")
        for change in result.schema_changes:
            lines.append(_schema_change_line(change))
    columns = {column.name: column for column in result.columns}
    for severity, heading in (("error", "failing checks:"), ("info", "notes:")):
        group = [finding for finding in result.findings if finding.severity == severity]
        if group:
            lines.append(heading)
        for finding in group:
            lines.append(f"  - {_finding_line(finding)}")
            lines.extend(_details(finding, columns.get(finding.column or "")))
    if result.stages_run:
        lines.append("stages_run: " + ",".join(str(s) for s in result.stages_run))
    return "\n".join(lines) + "\n"


def format_markdown(result: CheckResult, *, title: str = "sameout") -> str:
    rows = result.rows
    old_n = rows.old_n if rows.old_n is not None else ""
    new_n = rows.new_n if rows.new_n is not None else ""
    lines = [
        f"## {title}",
        "",
        f"**Verdict:** `{result.verdict}`",
        "",
        "| Field | Value |",
        "| --- | --- |",
        f"| Old rows | {old_n} |",
        f"| New rows | {new_n} |",
        f"| Row delta | {_row_delta(rows.old_n, rows.new_n) or '0'} |",
        f"| Dialect | {result.dialect} |",
        f"| Stages | {', '.join(str(s) for s in result.stages_run) or '—'} |",
        "",
    ]
    lines.extend(row_impact(rows))
    if result.message:
        lines.extend([result.message, ""])
    if result.schema_changes:
        lines.extend(["### Schema changes", "", "| Change | Column |", "| --- | --- |"])
        for change in result.schema_changes:
            lines.append(f"| {change.change} | {change.column or ''} |")
        lines.append("")
    failing = [finding for finding in result.findings if finding.severity != "info"]
    notes = [finding for finding in result.findings if finding.severity == "info"]
    if failing:
        lines.extend(["### Failing checks", "", "| Check | Column | Detail |", "| --- | --- | --- |"])
        for finding in failing:
            lines.append(f"| {finding.code} | {finding.column or ''} | {finding.message} |")
        lines.append("")
    if notes:
        lines.extend(["### Notes", "", "| Check | Column | Detail |", "| --- | --- | --- |"])
        for finding in notes:
            lines.append(f"| {finding.code} | {finding.column or ''} | {finding.message} |")
        lines.append("")
    return "\n".join(lines)


def _schema_change_line(change: SchemaChange) -> str:
    column = change.column or ""
    return f"  - {change.change} {column}".rstrip()


def _finding_line(finding: Finding) -> str:
    suffix = f" [{finding.column}]" if finding.column else ""
    return f"{finding.code}{suffix}: {finding.message}"


Number = int | float | str | None


def _number(value: Decimal) -> str:
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def format_change(label: str, old: Number, new: Number, *, rate: bool = False) -> tuple[str, str, str, str]:
    # Keep integer and fixed-point metrics exact, including values above 2**53.
    with localcontext() as ctx:
        ctx.prec = 80
        scale = 100 if rate else 1
        before = Decimal(str(old)) * scale if old is not None else None
        after = Decimal(str(new)) * scale if new is not None else None
        unit = "%" if rate else ""
        if before is None or after is None:
            left = _number(before) + unit if before is not None else "NULL"
            right = _number(after) + unit if after is not None else "NULL"
            return label, left, right, "n/a"
        delta = after - before
        # Shorten floating-point averages only when the displayed difference stays accurate.
        if isinstance(old, float) or isinstance(new, float):
            rounded = (Decimal(f"{before:.8g}"), Decimal(f"{after:.8g}"), Decimal(f"{delta:.8g}"))
            if rounded[1] - rounded[0] == rounded[2]:
                before, after, delta = rounded
        left = _number(before) + unit
        right = _number(after) + unit
        signed = ("+" if delta > 0 else "") + _number(delta)
        return label, left, right, signed + (" pp" if rate else "")


def _details(f: Finding, column: ColumnReport | None) -> list[str]:
    rows = [("Metric", "Before", "After", "Delta")]
    if f.code == "numeric_drift":
        for label, old, new in (
            ("Min", f.old_min, f.new_min),
            ("Mean", f.old_mean, f.new_mean),
            ("Max", f.old_max, f.new_max),
        ):
            if old is not None or new is not None:
                rows.append(format_change(label, old, new))
    elif f.code == "null_rate" and column:
        rows.append(format_change("NULL rate", column.old_null_rate, column.new_null_rate, rate=True))
    elif f.code == "nonfinite_rate" and column:
        rows.append(format_change("NaN/Inf rate", column.old_nonfinite_rate, column.new_nonfinite_rate, rate=True))
    elif f.code == "fanout" and f.old_dup_keys is not None:
        rows.append(format_change("Duplicate keys", f.old_dup_keys, f.new_dup_keys))
        rows.append(format_change("Max rows/key", f.old_max_rows_per_key, f.new_max_rows_per_key))
    elif f.code == "key_groups":
        rows.append(format_change("Key groups", f.old_groups, f.new_groups))
    if len(rows) == 1:
        scores = [f"{name}={value:.6g}" for name, value in (("PSI", f.psi), ("JS", f.js)) if value is not None]
        return ["    " + "  ".join(scores)] if scores else []
    return _aligned_rows(rows)


def numeric_impact(col: ColumnReport) -> list[str]:
    """Shared language for check, query and diff. All deltas are new minus old."""
    lines: list[str] = []
    pair = col.paired
    if pair and (pair.changed or pair.excluded_groups):
        if pair.compared:
            summary = (
                f"{pair.changed} of {pair.compared} matched pairs changed ({pair.changed / pair.compared:.2%}), "
                f"{pair.increased} increased, {pair.decreased} decreased"
            )
        else:
            summary = "No comparable pairs"
        if pair.excluded_groups:
            summary += f", {pair.excluded_groups} key groups excluded"
        lines.append(summary)
        if pair.changed and pair.mean_delta is not None and pair.mean_absolute_delta is not None:
            changes = [f"Mean change {pair.mean_delta:+.6g}", f"mean absolute change {pair.mean_absolute_delta:.6g}"]
            if pair.largest_increase is not None:
                changes.append(f"largest increase {pair.largest_increase:+.6g}")
            if pair.largest_decrease is not None:
                changes.append(f"largest decrease {pair.largest_decrease:+.6g}")
            lines.append(", ".join(changes))
            if pair.ci_level is not None and pair.ci_low is not None and pair.ci_high is not None:
                lines.append(f"{pair.ci_level:.0%} interval for mean change [{pair.ci_low:+.6g}, {pair.ci_high:+.6g}]")
    quantiles = []
    for key, change in (col.quantiles or {}).items():
        if change.old == change.new:
            continue
        label = "Median" if key == "p50" else key.upper()
        before = f"{change.old:.7g}" if change.old is not None else "n/a"
        after = f"{change.new:.7g}" if change.new is not None else "n/a"
        delta = f" ({change.delta:+.5g})" if change.delta is not None else ""
        quantiles.append(f"{label} {before} → {after}{delta}")
    if quantiles:
        lines.append(", ".join(quantiles))
    if col.wasserstein_1 is not None and (col.wasserstein_1 or lines):
        lines.append(f"Distribution distance (Wasserstein) {col.wasserstein_1:.6g} in column units")
    return lines


def format_aggregates(columns: list[ColumnReport], *, markdown: bool) -> str:
    """Show aggregate changes even when they fall below statistical thresholds."""
    rows = [("Metric", "Before", "After", "Delta")]
    for col in columns:
        if col.mean_equiv or col.sum_equiv:
            detail = col.mean_equiv or col.sum_equiv or ""
            if col.equiv_detail:
                mean_meta = col.equiv_detail.get("mean") if col.equiv_detail else None
                if isinstance(mean_meta, dict) and mean_meta.get("ci_low") is not None:
                    detail = (
                        f"{detail} "
                        f"Δ∈[{mean_meta.get('ci_low'):.4g},{mean_meta.get('ci_high'):.4g}] "
                        f"margin={mean_meta.get('delta')}"
                    )
            rows.append((f"Equiv [{col.name}]", detail, "", ""))
        if col.old_total != col.new_total:
            rows.append(format_change(f"Total [{col.name}]", col.old_total, col.new_total))
        if col.old_distinct != col.new_distinct:
            rows.append(format_change(f"Distinct [{col.name}]", col.old_distinct, col.new_distinct))
    impact = [f"- {col.name} — {line}" for col in columns for line in numeric_impact(col)]
    extra = "\n" + "\n".join(impact) + "\n" if impact else ""
    if len(rows) == 1:
        return extra
    if markdown:
        table = ["| " + " | ".join(row) + " |" for row in rows]
        table.insert(1, "| --- | ---: | ---: | ---: |")
        return "\n### Aggregate changes\n\n" + "\n".join(table) + "\n" + extra
    return "aggregate changes:\n" + "\n".join(_aligned_rows(rows)) + "\n" + extra


def _aligned_rows(rows: list[tuple[str, str, str, str]]) -> list[str]:
    widths = [max(map(len, cells)) for cells in zip(*rows, strict=True)]
    return [
        f"    {label:<{widths[0]}}  {old:>{widths[1]}}  {new:>{widths[2]}}  {delta:>{widths[3]}}"
        for label, old, new, delta in rows
    ]


def _row_delta(old_n: Any, new_n: Any) -> str:
    try:
        delta = int(new_n) - int(old_n)
    except (TypeError, ValueError):
        return ""
    if delta == 0:
        return "0"
    sign = "+" if delta > 0 else ""
    return f"{sign}{delta}"
