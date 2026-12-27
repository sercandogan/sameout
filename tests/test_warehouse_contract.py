"""Execute the same self-contained SELECTs through each runnable warehouse adapter."""

import os

import pytest

from sameout.adapters import open_adapter
from sameout.config.settings import Config
from sameout.engine.check import check_equivalence


@pytest.fixture(params=["duckdb", "postgres", "snowflake"])
def warehouse(request):
    name = request.param
    if name == "duckdb":
        target = ":memory:"
    else:
        variable = f"SAMEOUT_TEST_{name.upper()}_DSN"
        target = os.environ.get(variable)
        if not target:
            pytest.skip(f"Set {variable} to exercise the live adapter")
    adapter = open_adapter(adapter=name, dsn=target)
    try:
        yield adapter
    finally:
        adapter.close()


def test_numeric_warehouse_contract(warehouse):
    old = """
        SELECT 1 AS id, 10.00 AS amount, 'paid' AS status
        UNION ALL SELECT 2, 20.00, 'open'
        UNION ALL SELECT 3, 30.00, 'paid'
    """
    new = old.replace("10.00", "15.00").replace("30.00", "25.00")
    cfg = Config(key="id")
    assert check_equivalence(old, old, warehouse, cfg).verdict == "identical"
    result = check_equivalence(old, new, warehouse, cfg)
    assert result.verdict == "changed", result.message
    assert result.stages_run == [1, 2, 3], result.message
    assert result.rows.old_only == result.rows.new_only == 2
    amount = result.columns[1]
    assert amount.old_total == amount.new_total == 60
    assert amount.quantiles["p95"].old == pytest.approx(29)
    assert amount.quantiles["p95"].new == pytest.approx(24.5)
    assert amount.wasserstein_1 == pytest.approx(10 / 3)
    assert amount.paired.compared == 3
    assert amount.paired.increased == amount.paired.decreased == 1
    assert amount.paired.mean_delta == 0
    assert amount.paired.mean_absolute_delta == pytest.approx(10 / 3)


def test_drift_warehouse_contract(warehouse):
    from sameout.engine.stats import jensen_shannon, psi

    old = """
        SELECT 1 AS amount, 'a''b' AS status
        UNION ALL SELECT 1, 'a''b'
        UNION ALL SELECT 1, 'a''b'
        UNION ALL SELECT 1, 'open'
    """
    new = old.replace("UNION ALL SELECT 1, 'a''b'", "UNION ALL SELECT 2, 'open'")
    result = check_equivalence(old, new, warehouse, Config())
    assert result.verdict == "drifted"
    amount, status = result.columns
    assert amount.ks == pytest.approx(0.5)
    assert amount.psi == pytest.approx(psi([4, 0], [2, 2]))
    assert status.max_category_share_delta == pytest.approx(0.5)
    assert status.psi == pytest.approx(psi([3, 1], [1, 3]))
    assert status.js == pytest.approx(jensen_shannon({"a'b": 3, "open": 1}, {"a'b": 1, "open": 3}))
