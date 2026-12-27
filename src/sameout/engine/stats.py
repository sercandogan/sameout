"""Reference statistics used by the engine and tests.

PSI and binned KS for numeric columns are also compiled into SQL. These
Python implementations are the deterministic reference for Hypothesis tests
and for Benjamini-Hochberg correction plus KS p-values on compact metrics.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from statistics import NormalDist
from typing import Any, Literal

PSI_EPS = 1e-6


def quantile_edges(values: Sequence[float], n_bins: int = 10) -> list[float]:
    clean = sorted(v for v in values if v is not None and math.isfinite(v))
    if not clean:
        return []
    if n_bins < 1:
        n_bins = 1
    edges: list[float] = []
    last_index = len(clean) - 1
    for i in range(n_bins + 1):
        q = i / n_bins
        pos = q * last_index
        lo = int(math.floor(pos))
        hi = int(math.ceil(pos))
        if lo == hi:
            edges.append(float(clean[lo]))
        else:
            weight = pos - lo
            edges.append(float(clean[lo] * (1.0 - weight) + clean[hi] * weight))
    return collapse_edges(edges)


def collapse_edges(edges: Sequence[float]) -> list[float]:
    out: list[float] = []
    for edge in edges:
        value = float(edge)
        if not out or value > out[-1]:
            out.append(value)
    return out


def bin_counts(values: Sequence[float | None], edges: Sequence[float]) -> list[int]:
    collapsed = collapse_edges(edges)
    if not collapsed:
        n = sum(1 for v in values if v is not None and math.isfinite(float(v)))
        return [n] if n else [0]
    if len(collapsed) == 1:
        # Match Stage 3: bin 0 is the constant, bin 1 is any other finite value.
        constant = collapsed[0]
        counts = [0, 0]
        for raw in values:
            if raw is None:
                continue
            value = float(raw)
            if not math.isfinite(value):
                continue
            counts[0 if value == constant else 1] += 1
        return counts
    n_bins = len(collapsed) - 1
    counts = [0] * n_bins
    for raw in values:
        if raw is None:
            continue
        value = float(raw)
        if not math.isfinite(value):
            continue
        idx = n_bins - 1
        for i in range(1, len(collapsed)):
            if value <= collapsed[i]:
                idx = i - 1
                break
        counts[idx] += 1
    return counts


def _pct(counts: Sequence[int], eps: float = PSI_EPS) -> list[float]:
    total = float(sum(counts))
    if total <= 0:
        return [eps] * len(counts)
    return [max(c / total, eps) for c in counts]


def psi(expected_counts: Sequence[int], actual_counts: Sequence[int], eps: float = PSI_EPS) -> float:
    if len(expected_counts) != len(actual_counts):
        raise ValueError("PSI requires aligned bin counts")
    if not expected_counts:
        return 0.0
    expected = _pct(expected_counts, eps)
    actual = _pct(actual_counts, eps)
    total = 0.0
    for exp_p, act_p in zip(expected, actual, strict=True):
        total += (act_p - exp_p) * math.log(act_p / exp_p)
    return total


def binned_ks(old_counts: Sequence[int], new_counts: Sequence[int]) -> float:
    if len(old_counts) != len(new_counts):
        raise ValueError("KS requires aligned bin counts")
    n1 = float(sum(old_counts))
    n2 = float(sum(new_counts))
    if n1 <= 0 or n2 <= 0:
        return 0.0
    cdf1 = 0.0
    cdf2 = 0.0
    dist = 0.0
    for c1, c2 in zip(old_counts, new_counts, strict=True):
        cdf1 += c1 / n1
        cdf2 += c2 / n2
        dist = max(dist, abs(cdf1 - cdf2))
    return dist


def ks_pvalue(d: float, n1: int, n2: int) -> float:
    if n1 <= 0 or n2 <= 0 or d <= 0:
        return 1.0
    ne = (n1 * n2) / (n1 + n2)
    lam = (math.sqrt(ne) + 0.12 + 0.11 / math.sqrt(ne)) * d
    # For lambda <= 0.1 the Kolmogorov CDF is below 1e-50. The survival
    # probability rounds to 1, but the alternating series converges slowly.
    if lam <= 0.1:
        return 1.0
    total = 0.0
    for k in range(1, 101):
        total += ((-1) ** (k - 1)) * math.exp(-2.0 * k * k * lam * lam)
    p = 2.0 * total
    if p < 0.0:
        return 0.0
    if p > 1.0:
        return 1.0
    return p


def benjamini_hochberg(p_values: Sequence[float]) -> list[float]:
    n = len(p_values)
    if n == 0:
        return []
    order = sorted(range(n), key=lambda i: p_values[i])
    adjusted = [0.0] * n
    running = 1.0
    for rank in range(n, 0, -1):
        idx = order[rank - 1]
        value = min(running, p_values[idx] * n / rank)
        running = value
        adjusted[idx] = min(1.0, value)
    return adjusted


def _normalize_mass(counts: Mapping[str, float], keys: Sequence[str], eps: float) -> dict[str, float]:
    total = float(sum(counts.get(k, 0.0) for k in keys))
    if total <= 0:
        return {k: eps for k in keys}
    return {k: max(counts.get(k, 0.0) / total, eps) for k in keys}


def categorical_psi(
    old_counts: Mapping[str, float],
    new_counts: Mapping[str, float],
    eps: float = PSI_EPS,
) -> float:
    keys = sorted(set(old_counts) | set(new_counts))
    if not keys:
        return 0.0
    p = _normalize_mass(old_counts, keys, eps)
    q = _normalize_mass(new_counts, keys, eps)
    total = 0.0
    for key in keys:
        total += (q[key] - p[key]) * math.log(q[key] / p[key])
    return total


EquivalenceStatus = Literal["equivalent", "drifted", "inconclusive"]


def tost_mean_rel_equivalence(
    *,
    mean_old: float,
    mean_new: float,
    std_old: float | None,
    std_new: float | None,
    n_old: int,
    n_new: int,
    rel_tol: float,
    alpha: float,
    min_rows: int,
    allow_observed_match: bool = False,
) -> tuple[EquivalenceStatus, dict[str, Any]]:
    """Two one-sided tests (normal approximation) for |mean_new - mean_old| < rel_tol * ref_mean."""
    diff = mean_new - mean_old
    delta = rel_tol * max(abs(mean_old), abs(mean_new), 1e-12)
    meta: dict[str, Any] = {
        "mean_old": mean_old, "mean_new": mean_new, "diff": diff, "rel_tol": rel_tol,
        "delta": delta, "n_old": n_old, "n_new": n_new, "method": "observed",
    }
    too_small = min(n_old, n_new) < max(min_rows, 2)
    if too_small or std_old is None or std_new is None:
        if allow_observed_match and diff == 0 and min(n_old, n_new) > 0:
            meta["reason"] = "equal_observed_values"
            return "equivalent", meta
        meta["reason"] = "min_rows" if too_small else "missing_std"
        return "inconclusive", meta
    se = math.hypot(std_old / math.sqrt(n_old), std_new / math.sqrt(n_new))
    if not math.isfinite(se):
        meta["reason"] = "nonfinite_standard_error"
        return "inconclusive", meta
    if se == 0:
        meta["reason"] = "constant"
        return ("equivalent" if abs(diff) <= delta else "drifted"), meta

    # Two one-sided tests at alpha correspond to a central 1 - 2*alpha interval.
    half_width = NormalDist().inv_cdf(1 - alpha) * se
    low, high = diff - half_width, diff + half_width
    meta.update(
        method="normal_tost", se=se, ci_level=1 - 2 * alpha, ci_low=low, ci_high=high,
        p_upper=0.5 * math.erfc((delta - diff) / se / math.sqrt(2)),
        p_lower=0.5 * math.erfc((delta + diff) / se / math.sqrt(2)),
    )
    if low > -delta and high < delta:
        return "equivalent", meta
    if low > delta or high < -delta:
        return "drifted", meta
    meta["reason"] = "interval_overlaps_margin"
    return "inconclusive", meta


def tost_sum_rel_equivalence(
    *,
    sum_old: float,
    sum_new: float,
    std_old: float | None,
    std_new: float | None,
    n_old: int,
    n_new: int,
    rel_tol: float,
    alpha: float,
    min_rows: int,
    allow_observed_match: bool = False,
) -> tuple[EquivalenceStatus, dict[str, Any]]:
    # Scale each observation by its side's count so the estimated means are
    # totals and the standard errors are sqrt(n) * std, even for unequal n.
    status, meta = tost_mean_rel_equivalence(
        mean_old=sum_old,
        mean_new=sum_new,
        std_old=std_old * n_old if std_old is not None else None,
        std_new=std_new * n_new if std_new is not None else None,
        n_old=n_old,
        n_new=n_new,
        rel_tol=rel_tol,
        alpha=alpha,
        min_rows=min_rows,
        allow_observed_match=allow_observed_match,
    )
    del meta["mean_old"], meta["mean_new"]
    meta["sum_old"] = sum_old
    meta["sum_new"] = sum_new
    return status, meta


def jensen_shannon(
    old_counts: Mapping[str, float],
    new_counts: Mapping[str, float],
    eps: float = PSI_EPS,
) -> float:
    keys = sorted(set(old_counts) | set(new_counts))
    if not keys:
        return 0.0
    p = _normalize_mass(old_counts, keys, eps)
    q = _normalize_mass(new_counts, keys, eps)
    total = 0.0
    for key in keys:
        m = 0.5 * (p[key] + q[key])
        if p[key] > 0:
            total += 0.5 * p[key] * math.log(p[key] / m)
        if q[key] > 0:
            total += 0.5 * q[key] * math.log(q[key] / m)
    return total
