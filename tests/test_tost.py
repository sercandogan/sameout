from __future__ import annotations

from sameout.engine.stats import tost_mean_rel_equivalence


def test_tost_identical_means_pass() -> None:
    status, meta = tost_mean_rel_equivalence(
        mean_old=100.0,
        mean_new=100.0,
        std_old=10.0,
        std_new=10.0,
        n_old=500,
        n_new=500,
        rel_tol=0.05,
        alpha=0.05,
        min_rows=100,
    )
    assert status == "equivalent"
    assert meta["p_upper"] is not None and meta["p_lower"] is not None


def test_tost_large_shift_fails() -> None:
    status, _ = tost_mean_rel_equivalence(
        mean_old=100.0,
        mean_new=200.0,
        std_old=5.0,
        std_new=5.0,
        n_old=500,
        n_new=500,
        rel_tol=0.05,
        alpha=0.05,
        min_rows=100,
    )
    assert status == "drifted"


def test_tost_low_sample_inconclusive() -> None:
    status, meta = tost_mean_rel_equivalence(
        mean_old=1.0,
        mean_new=1.01,
        std_old=1.0,
        std_new=1.0,
        n_old=10,
        n_new=10,
        rel_tol=0.001,
        alpha=0.05,
        min_rows=100,
    )
    assert status == "inconclusive"
    assert meta.get("reason") == "min_rows"


def _compare(new=100.0, std=10.0, n=200, alpha=0.05, tolerance=0.02):
    return tost_mean_rel_equivalence(
        mean_old=100.0,
        mean_new=new,
        std_old=std,
        std_new=std,
        n_old=n,
        n_new=n,
        rel_tol=tolerance,
        alpha=alpha,
        min_rows=100,
    )


def test_small_changes_require_evidence():
    assert _compare(new=100.01, n=10)[0] == "inconclusive"
    assert _compare(new=100.01, std=None)[0] == "inconclusive"
    assert _compare(new=100.01, std=0.0)[0] == "equivalent"


def test_overlapping_interval_is_not_proof_of_drift():
    assert _compare(new=101)[0] == "inconclusive"
    assert _compare(new=103)[0] == "inconclusive"
    assert _compare(new=105)[0] == "drifted"


def test_tost_interval_tracks_alpha():
    import pytest

    for alpha, critical in [(0.05, 1.64485363), (0.01, 2.32634787)]:
        status, meta = _compare(alpha=alpha)
        assert meta["ci_level"] == pytest.approx(1 - 2 * alpha)
        assert meta["ci_high"] == pytest.approx(critical)
        assert meta["ci_low"] == pytest.approx(-critical)
        assert status == ("equivalent" if alpha == 0.05 else "inconclusive")


def test_fixed_seed_operating_characteristics():
    from random import Random

    rng = Random(42)
    # At SE = 1, a true difference at the upper margin should rarely pass.
    boundary = 100 / 0.95
    offsets = [rng.gauss(0, 1) for _ in range(1000)]

    def passes(center):
        return sum(_compare(center + x, tolerance=0.05)[0] == "equivalent" for x in offsets)

    assert passes(100) >= 990
    assert 20 <= passes(boundary) <= 80
    assert passes(110) == 0
