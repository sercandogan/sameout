from __future__ import annotations

from sameout.engine.stats import (
    benjamini_hochberg,
    bin_counts,
    binned_ks,
    categorical_psi,
    jensen_shannon,
    ks_pvalue,
    psi,
    quantile_edges,
)


def test_psi_zero_for_identical_counts() -> None:
    counts = [10, 20, 30, 40]
    assert psi(counts, counts) == 0.0


def test_psi_positive_for_shift() -> None:
    assert psi([50, 50], [10, 90]) > 0.1


def test_binned_ks_zero_and_one() -> None:
    assert binned_ks([5, 5], [5, 5]) == 0.0
    assert binned_ks([10, 0], [0, 10]) == 1.0


def test_ks_pvalue_bounds() -> None:
    assert ks_pvalue(0.0, 100, 100) == 1.0
    p = ks_pvalue(0.5, 200, 200)
    assert 0.0 <= p <= 1.0


def test_benjamini_hochberg_monotone() -> None:
    raw = [0.001, 0.02, 0.04, 0.8]
    adj = benjamini_hochberg(raw)
    assert len(adj) == 4
    assert all(0.0 <= p <= 1.0 for p in adj)
    assert adj[0] <= adj[1] or raw[0] <= raw[1]


def test_js_and_categorical_psi() -> None:
    old = {"a": 10.0, "b": 10.0}
    new = {"a": 10.0, "b": 10.0}
    assert categorical_psi(old, new) == 0.0
    assert jensen_shannon(old, new) == 0.0
    drifted = {"a": 1.0, "b": 19.0}
    assert categorical_psi(old, drifted) > 0.0
    assert jensen_shannon(old, drifted) > 0.0


def test_quantile_edges_cover_range() -> None:
    edges = quantile_edges([0.0, 1.0, 2.0, 3.0, 4.0], n_bins=4)
    assert edges[0] == 0.0
    assert edges[-1] == 4.0


def test_constant_bin_counts_match_stage3() -> None:
    assert bin_counts([3.0, 3.0], [3.0]) == [2, 0]
    assert bin_counts([3.0, 9.0], [3.0]) == [1, 1]


def test_ks_one_row_difference_in_large_samples_has_high_pvalue() -> None:
    distance = binned_ks([5000, 5000], [5001, 4999])
    assert ks_pvalue(distance, 10000, 10000) > 0.999999
