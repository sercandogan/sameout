from __future__ import annotations

import duckdb

from sameout.adapters.duckdb import DuckDBAdapter
from sameout.config.settings import Config
from sameout.engine.check import check_equivalence


def _adapter() -> tuple[duckdb.DuckDBPyConnection, DuckDBAdapter]:
    con = duckdb.connect(":memory:")
    return con, DuckDBAdapter(":memory:", connection=con, timeout_s=30)


def test_nested_cte_and_limit_identical() -> None:
    con, adapter = _adapter()
    try:
        con.execute("CREATE TABLE t AS SELECT i AS id, i * 1.5 AS x FROM range(20) r(i)")
        old = """
            WITH u AS (SELECT id, x FROM t)
            SELECT id, x FROM u ORDER BY x DESC, id DESC LIMIT 5
        """
        new = "SELECT id, x FROM t ORDER BY x DESC, id DESC LIMIT 5"
        result = check_equivalence(old, new, adapter, Config(preset="exact"))
        assert result.verdict == "identical"
    finally:
        adapter.close()
        con.close()


def test_empty_vs_nonempty_changed() -> None:
    con, adapter = _adapter()
    try:
        con.execute("CREATE TABLE t AS SELECT 1 AS id")
        result = check_equivalence(
            "SELECT id FROM t WHERE 1 = 0",
            "SELECT id FROM t",
            adapter,
            Config(preset="exact"),
        )
        assert result.verdict == "changed"
        assert result.rows["old_n"] == 0
        assert result.rows["new_n"] == 1
    finally:
        adapter.close()
        con.close()


def test_all_null_column_identical_and_shift() -> None:
    con, adapter = _adapter()
    try:
        con.execute("CREATE TABLE t AS SELECT i AS id, CAST(NULL AS DOUBLE) AS x FROM range(5) r(i)")
        same = check_equivalence("SELECT id, x FROM t", "SELECT id, x FROM t", adapter, Config(preset="exact"))
        assert same.verdict == "identical"
        shifted = check_equivalence(
            "SELECT id, x FROM t",
            "SELECT id, COALESCE(x, 0) AS x FROM t",
            adapter,
            Config(preset="exact"),
        )
        assert shifted.verdict == "changed"
    finally:
        adapter.close()
        con.close()


def test_constant_column_bins_detect_shift() -> None:
    con, adapter = _adapter()
    try:
        con.execute("CREATE TABLE t AS SELECT i AS id FROM range(12) r(i)")
        result = check_equivalence(
            "SELECT id, 3.0 AS x FROM t",
            "SELECT id, 9.0 AS x FROM t",
            adapter,
            Config(preset="exact"),
        )
        assert result.verdict == "changed"
    finally:
        adapter.close()
        con.close()


def test_bool_date_timestamp_decimal() -> None:
    con, adapter = _adapter()
    try:
        con.execute(
            """
            CREATE TABLE t AS
            SELECT
              i AS id,
              (i % 2 = 0) AS flag,
              DATE '2024-01-01' + CAST(i AS INTEGER) AS d,
              TIMESTAMP '2024-01-01 00:00:00' + (i * INTERVAL 1 HOUR) AS ts,
              CAST(i AS DECIMAL(10, 2)) AS amt
            FROM range(8) r(i)
            """
        )
        same = check_equivalence(
            "SELECT id, flag, d, ts, amt FROM t",
            "SELECT id, flag, d, ts, amt FROM t",
            adapter,
            Config(preset="exact"),
        )
        assert same.verdict == "identical"
        changed = check_equivalence(
            "SELECT id, flag, d, ts, amt FROM t",
            "SELECT id, TRUE AS flag, d, ts, amt FROM t",
            adapter,
            Config(preset="exact"),
        )
        assert changed.verdict == "changed"
    finally:
        adapter.close()
        con.close()


def test_nan_and_inf_are_checksum_stable_and_distinct() -> None:
    con, adapter = _adapter()
    try:
        con.execute(
            """
            CREATE TABLE t AS
            SELECT 1 AS id, 'NaN'::DOUBLE AS x
            UNION ALL
            SELECT 2, 'Infinity'::DOUBLE
            UNION ALL
            SELECT 3, 1.25
            """
        )
        same = check_equivalence("SELECT id, x FROM t", "SELECT id, x FROM t", adapter, Config(preset="exact"))
        assert same.verdict == "identical"
        changed = check_equivalence(
            "SELECT id, x FROM t",
            "SELECT id, CASE WHEN id = 1 THEN 0 ELSE x END AS x FROM t",
            adapter,
            Config(preset="exact"),
        )
        assert changed.verdict == "changed"
    finally:
        adapter.close()
        con.close()


def test_float_rounding_treats_tiny_noise_as_identical() -> None:
    con, adapter = _adapter()
    try:
        con.execute("CREATE TABLE t AS SELECT 1 AS id, 1.0000001 AS x")
        result = check_equivalence(
            "SELECT id, x FROM t",
            "SELECT id, 1.0000002 AS x FROM t",
            adapter,
            Config.for_test(preset="exact", float_decimals=6),
        )
        assert result.verdict == "identical"
    finally:
        adapter.close()
        con.close()
