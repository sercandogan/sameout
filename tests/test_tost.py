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
