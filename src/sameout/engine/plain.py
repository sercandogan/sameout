"""Plain-English summaries for engineers who do not work in statistics daily."""

from __future__ import annotations

from sameout.config.settings import Config
from sameout.engine.models import CheckResult, ColumnReport


def format_plain(result: CheckResult, cfg: Config, *, title: str = "sameout", verbose: bool = False) -> str:
    lines: list[str] = []
    header = title if title != "sameout" else ""
    if header:
        lines.append(header)
    if result.verdict in ("identical", "equivalent"):
        summary = f"PASS {header or 'query'} — {cfg.tolerance_phrase()}"
        if result.verdict == "identical":
            summary = f"PASS {header or 'query'} — identical rows"
        if result.message:
            summary += f" ({result.message})"
        lines.append(summary)
    elif result.verdict == "inconclusive":
        lines.append(f"INCONCLUSIVE {header or 'query'} — sample too small to prove {cfg.tolerance_phrase()}")
    elif result.verdict == "unverified":
        lines.append(f"UNVERIFIED {header or 'query'} — {result.message or 'could not complete check'}")
    else:
        detail = result.message or ""
        if not detail and any(f.code == "deleted" for f in result.findings):
            detail = "SQL file was deleted relative to the base ref"
        suffix = f" — {detail}" if detail else ""
        lines.append(f"FAIL {header or 'query'} — result changed ({result.verdict}){suffix}")

    for line in _column_lines(result, cfg):
        if line not in lines:
            lines.append(line)

    blocking = [f for f in result.findings if f.severity == "error"]
    if blocking and result.verdict not in ("identical", "equivalent"):
        for finding in blocking:
            if finding.code in {"keyed_mismatch", "row_mismatch"}:
                lines.append(f"FAIL rows — normalized data differs ({finding.code})")
            elif finding.code == "row_count":
                if finding.pct:
                    lines.append(f"FAIL row_count — count changed by {finding.pct:.2%}")
                else:
                    lines.append("FAIL row_count")
            elif finding.code == "inconclusive":
                lines.append(
                    f"INCONCLUSIVE — only {result.rows.old_n or '?'} rows; "
                    f"use preset = \"exact\" or narrow --where"
                )

    if verbose:
        lines.append("")
        lines.append("verbose:")
        for col in result.columns:
            bits = []
            if col.psi is not None:
                bits.append(f"PSI={col.psi:.4g}")
            if col.ks is not None:
                bits.append(f"KS={col.ks:.4g}")
            if col.js is not None:
                bits.append(f"JS={col.js:.4g}")
            if col.ks_pvalue_bh is not None:
                bits.append(f"p_bh={col.ks_pvalue_bh:.4g}")
            if col.mean_equiv:
                bits.append(f"mean={col.mean_equiv}")
            if bits:
                lines.append(f"  {col.name}: " + " ".join(bits))
    return "\n".join(lines) + "\n"


def format_plain_markdown(result: CheckResult, cfg: Config, *, title: str, verbose: bool = False) -> str:
    body = format_plain(result, cfg, title=title, verbose=verbose).strip()
    return f"## {title}\n\n```text\n{body}\n```\n"


def _column_lines(result: CheckResult, cfg: Config) -> list[str]:
    limit = cfg.display_tolerance
    limit_pct = (limit * 100) if limit else None
    out: list[str] = []
    for col in result.columns:
        if col.checked is False:
            continue
        phrase = _numeric_line(col.name, col, limit_pct, cfg)
        if phrase:
            out.append(phrase)
    if not out and result.verdict == "inconclusive":
        n = result.rows.old_n or result.rows.new_n
        if n is not None:
            out.append(
                f"INCONCLUSIVE — only {n} rows, too small to prove {cfg.tolerance_phrase()} "
                f'(use preset = "exact" or widen --where)'
            )
    return out


def _numeric_line(name: str, col: ColumnReport, limit_pct: float | None, cfg: Config) -> str | None:
    meta = (col.equiv_detail or {}).get("mean") if col.equiv_detail else None
    if not isinstance(meta, dict) and col.mean_equiv is None:
        return None
    if col.mean_equiv == "equivalent":
        obs = meta.get("diff") if isinstance(meta, dict) else None
        obs_pct = _rel_pct(obs, meta)
        ci = ""
        if isinstance(meta, dict) and meta.get("ci_low") is not None:
            lo = _rel_pct(meta["ci_low"], meta)
            hi = _rel_pct(meta["ci_high"], meta)
            if lo is not None and hi is not None:
                ci = f", 95% range [{lo:+.2g}%, {hi:+.2g}%]"
        obs_s = f"{obs_pct:+.2g}%" if obs_pct is not None else "within margin"
        lim = f"±{limit_pct:g}%" if limit_pct else cfg.tolerance_phrase()
        return f"PASS {name} — within {lim} (observed {obs_s}{ci})"
    if col.mean_equiv == "drifted":
        obs_pct = _rel_pct(meta.get("diff") if isinstance(meta, dict) else None, meta)
        lim = f"±{limit_pct:g}%" if limit_pct else cfg.tolerance_phrase()
        shift = f"{obs_pct:+.1f}%" if obs_pct is not None else "beyond margin"
        return f"FAIL {name} — shifted {shift} (limit {lim})"
    if col.mean_equiv == "inconclusive":
        n = meta.get("mean_old") if isinstance(meta, dict) else None
        lim = f"±{limit_pct:g}%" if limit_pct else cfg.tolerance_phrase()
        return (
            f"INCONCLUSIVE {name} — only {int(n) if n else '?'} rows, "
            f"too small to prove {lim} (use preset = \"exact\" or widen --where)"
        )
    return None


def _rel_pct(diff: object, meta: dict[str, object] | None) -> float | None:
    if diff is None or meta is None or not isinstance(diff, (int, float)):
        return None
    try:
        d = float(diff)
        mo = meta.get("mean_old", 0)
        mn = meta.get("mean_new", 0)
        mo_f = float(mo) if isinstance(mo, (int, float)) else 0.0
        mn_f = float(mn) if isinstance(mn, (int, float)) else 0.0
        ref = max(abs(mo_f), abs(mn_f), 1e-12)
        return (d / ref) * 100
    except (TypeError, ValueError):
        return None
