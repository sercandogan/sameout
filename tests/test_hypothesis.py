from __future__ import annotations

import math

import duckdb
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from sameout.adapters.duckdb import DuckDBAdapter
from sameout.config.settings import Config
from sameout.engine.check import check_equivalence
from sameout.engine.stats import binned_ks, psi, quantile_edges
from sameout.sqlgen.compile import compile_stage1

SETTINGS = settings(
    max_examples=25,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture],
)

ints = st.integers(min_value=-50, max_value=50)
floats = st.floats(min_value=-100, max_value=100, allow_nan=False, allow_infinity=False, width=32)
opt_ints = st.one_of(st.none(), ints)


def _adapter_from_rows(rows: list[tuple[int | None, float | None, str | None]]) -> DuckDBAdapter:
    con = duckdb.connect(":memory:")
    con.execute("CREATE TABLE t (k INTEGER, x DOUBLE, c VARCHAR)")
    if rows:
        con.executemany("INSERT INTO t VALUES (?, ?, ?)", rows)
    return DuckDBAdapter(":memory:", connection=con, timeout_s=30)


@SETTINGS
@given(
    rows=st.lists(
        st.tuples(opt_ints, st.one_of(st.none(), floats), st.one_of(st.none(), st.sampled_from(["a", "b", "c"]))),
        min_size=0,
        max_size=40,
    )
)
def test_checksum_row_order_invariance(rows: list[tuple[int | None, float | None, str | None]]) -> None:
    adapter = _adapter_from_rows(rows)
    try:
        sql_a = "SELECT k, x, c FROM t"
        sql_b = "SELECT k, x, c FROM t ORDER BY k DESC NULLS LAST, x DESC NULLS LAST, c DESC NULLS LAST"
        result = check_equivalence(sql_a, sql_b, adapter, Config(preset="exact"))
        assert result.verdict == "identical"
    finally:
        adapter.close()
        adapter._conn.close()


@SETTINGS
@given(
    rows=st.lists(st.tuples(ints, floats), min_size=1, max_size=30),
    extra=st.tuples(ints, floats),
)
def test_checksum_detects_row_change(rows: list[tuple[int, float]], extra: tuple[int, float]) -> None:
    con = duckdb.connect(":memory:")
    con.execute("CREATE TABLE t (k INTEGER, x DOUBLE)")
    con.executemany("INSERT INTO t VALUES (?, ?)", rows)
    adapter = DuckDBAdapter(":memory:", connection=con, timeout_s=30)
    try:
        old = "SELECT k, x FROM t"
        # A changed constant projection is a different multiset unless the table is empty.
        new = "SELECT k, x + 1 AS x FROM t"
        result = check_equivalence(old, new, adapter, Config(preset="exact"))
        assert result.rows["old_checksum"] != result.rows["new_checksum"]
        assert result.verdict == "changed"
    finally:
        adapter.close()
        con.close()
    _ = extra


@SETTINGS
@given(values=st.lists(floats, min_size=5, max_size=40))
def test_psi_ks_identical_is_zero(values: list[float]) -> None:
    edges = quantile_edges(values, n_bins=5)
    from sameout.engine.stats import bin_counts

    counts = bin_counts(values, edges)
    assert psi(counts, counts) == 0.0
    assert binned_ks(counts, counts) == 0.0


@SETTINGS
@given(
    left=st.lists(floats, min_size=8, max_size=30),
    right=st.lists(floats, min_size=8, max_size=30),
)
def test_psi_ks_symmetric_bounds(left: list[float], right: list[float]) -> None:
    edges = quantile_edges(left + right, n_bins=5)
    from sameout.engine.stats import bin_counts

    a = bin_counts(left, edges)
    b = bin_counts(right, edges)
    d = binned_ks(a, b)
    assert 0.0 <= d <= 1.0
    p = psi(a, b)
    assert p >= -1e-12
    assert math.isfinite(p)


@SETTINGS
@given(n=st.integers(min_value=2, max_value=8))
def test_duplicate_key_fanout(n: int) -> None:
    con = duckdb.connect(":memory:")
    con.execute("CREATE TABLE parent (id INTEGER, v INTEGER)")
    con.execute("CREATE TABLE child (id INTEGER, parent_id INTEGER)")
    con.executemany("INSERT INTO parent VALUES (?, ?)", [(i, i) for i in range(n)])
    con.executemany("INSERT INTO child VALUES (?, ?)", [(i, i % n) for i in range(n * 2)])
    adapter = DuckDBAdapter(":memory:", connection=con, timeout_s=30)
    try:
        old = "SELECT id, v FROM parent"
        new = "SELECT p.id, p.v FROM parent p JOIN child c ON c.parent_id = p.id"
        result = check_equivalence(old, new, adapter, Config(key="id"))
        assert result.verdict == "changed"
        assert any(finding.code == "fanout" for finding in result.findings)
    finally:
        adapter.close()
        con.close()


@SETTINGS
@given(rows=st.lists(st.tuples(ints, floats), min_size=0, max_size=20))
def test_cte_rewrite_matches_base_query(rows: list[tuple[int, float]]) -> None:
    con = duckdb.connect(":memory:")
    con.execute("CREATE TABLE t (k INTEGER, x DOUBLE)")
    if rows:
        con.executemany("INSERT INTO t VALUES (?, ?)", rows)
    adapter = DuckDBAdapter(":memory:", connection=con, timeout_s=30)
    try:
        old = "SELECT k, x FROM t WHERE x > 0"
        new = "WITH pos AS (SELECT k, x FROM t WHERE x > 0) SELECT k, x FROM pos"
        result = check_equivalence(old, new, adapter, Config(preset="exact"))
        assert result.verdict == "identical"
    finally:
        adapter.close()
        con.close()


def test_stage1_sql_runs_on_null_and_empty() -> None:
    con = duckdb.connect(":memory:")
    con.execute("CREATE TABLE t (k INTEGER, x DOUBLE)")
    adapter = DuckDBAdapter(":memory:", connection=con, timeout_s=30)
    try:
        sql = compile_stage1(
            "SELECT k, x FROM t",
            "SELECT k, x FROM t",
            [("k", "int"), ("x", "float")],
            dialect="duckdb",
            float_decimals=6,
        )
        rows = adapter.execute(sql)
        assert int(rows[0]["old_n"]) == 0
        con.execute("INSERT INTO t VALUES (1, NULL), (NULL, 2.5)")
        rows = adapter.execute(sql)
        assert int(rows[0]["old_n"]) == 2
        assert rows[0]["old_sum1"] == rows[0]["new_sum1"]
    finally:
        adapter.close()
        con.close()
