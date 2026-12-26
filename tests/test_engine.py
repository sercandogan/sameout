from __future__ import annotations

from typing import Any

from sameout.adapters.duckdb import DuckDBAdapter
from sameout.common.canonical import dumps
from sameout.config.settings import Config, StatisticalChecks
from sameout.engine.check import check_equivalence


def test_identical_and_row_order_invariant(adapter: DuckDBAdapter) -> None:
    old = "SELECT order_id, amount FROM orders"
    new = "SELECT order_id, amount FROM orders ORDER BY amount DESC, order_id DESC"
    result = check_equivalence(old, new, adapter, Config(preset="exact"))
    assert result.verdict == "identical"
    assert result.stages_run == [1]
    assert result.rows["old_n"] == result.rows["new_n"]


def test_empty_tables_identical(adapter: DuckDBAdapter) -> None:
    sql = "SELECT order_id, amount FROM orders WHERE 1 = 0"
    result = check_equivalence(sql, sql, adapter, Config(preset="exact"))
    assert result.verdict == "identical"
    assert result.rows["old_n"] == 0


def test_nulls_are_checksum_stable(adapter: DuckDBAdapter) -> None:
    sql = "SELECT order_id, status, discount FROM orders"
    result = check_equivalence(sql, sql, adapter, Config(preset="exact"))
    assert result.verdict == "identical"


def test_write_is_unverified(adapter: DuckDBAdapter) -> None:
    result = check_equivalence("DELETE FROM orders", "SELECT 1 AS x", adapter, Config(preset="exact"))
    assert result.verdict == "unverified"
    assert result.exit_code == 3


def test_json_is_byte_identical(adapter: DuckDBAdapter) -> None:
    sql = "SELECT order_id, amount FROM orders WHERE amount > 12"
    a = dumps(check_equivalence(sql, sql, adapter, Config(preset="exact")).to_dict())
    b = dumps(check_equivalence(sql, sql, adapter, Config(preset="exact")).to_dict())
    assert a == b


def test_fanout_detected_with_key(adapter: DuckDBAdapter) -> None:
    old = "SELECT order_id, amount FROM orders"
    new = """
        SELECT o.order_id, o.amount
        FROM orders o
        JOIN order_items i ON i.order_id = o.order_id
    """
    result = check_equivalence(old, new, adapter, Config(key="order_id"))
    assert result.verdict == "changed"
    assert any(finding.code == "fanout" for finding in result.findings)


def test_keyed_swap_fails_even_when_profiles_match(adapter: DuckDBAdapter) -> None:
    old = "SELECT * FROM (VALUES (1, 10), (2, 20)) t(id, amount)"
    new = "SELECT * FROM (VALUES (1, 20), (2, 10)) t(id, amount)"
    result = check_equivalence(old, new, adapter, Config(key="id"))
    assert result.exit_code == 1
    assert any(f.code == "keyed_mismatch" and f.key == "id" for f in result.findings)
    strict = check_equivalence(old, new, adapter)
    assert strict.exit_code == 1
    assert any(f.code == "row_mismatch" for f in strict.findings)


def test_keyed_rounding_and_row_order(adapter: DuckDBAdapter) -> None:
    old = "SELECT * FROM (VALUES (1, 1.231::DOUBLE), (1, NULL), (2, 3.0)) t(id, amount)"
    new = old.replace("1.231", "1.232") + " ORDER BY amount DESC"
    cfg2 = Config.for_test(preset="exact", key="id", float_decimals=2)
    cfg3 = Config.for_test(preset="exact", key="id", float_decimals=3)
    assert check_equivalence(old, new, adapter, cfg2).exit_code == 0
    assert check_equivalence(old, new, adapter, cfg3).exit_code == 1


def test_large_integer_drift(adapter: DuckDBAdapter) -> None:
    old = "SELECT 9007199254740992 AS x"
    new = "SELECT 9007199254740993 AS x"
    result = check_equivalence(old, new, adapter)
    assert result.exit_code == 1
    assert result.columns[0].new_min == 9007199254740993


def test_large_decimal_drift(adapter: DuckDBAdapter) -> None:
    old = "SELECT 9007199254740992.01::DECIMAL(20,2) AS x"
    new = old.replace(".01", ".02")
    result = check_equivalence(old, new, adapter)
    assert result.exit_code == 1
    assert "9007199254740992.02" in dumps(result.to_dict())


def test_uuidv7_is_unverified(adapter: DuckDBAdapter) -> None:
    sql = "SELECT uuidv7() AS id"
    assert check_equivalence(sql, sql, adapter).exit_code == 3


def test_keyed_counts_duplicate_and_null_keys(adapter: DuckDBAdapter) -> None:
    old = "SELECT * FROM (VALUES (NULL, 10), (NULL, 10), (2, 20), (2, 20)) t(id, amount)"
    new = "SELECT * FROM (VALUES (NULL, 10), (NULL, 20), (2, 10), (2, 20)) t(id, amount)"
    result = check_equivalence(old, new, adapter, Config(key="id"))
    assert result.exit_code == 1
    assert any(f.code == "keyed_mismatch" for f in result.findings)


def test_keyed_drift_is_diagnostic(adapter: DuckDBAdapter) -> None:
    result = check_equivalence("SELECT 1 id, 2 x", "SELECT 1 id, 3 x", adapter, Config(key="id"))
    assert [f.code for f in result.findings if f.severity == "error"] == ["keyed_mismatch"]
    assert any(f.code == "numeric_drift" and f.severity == "info" for f in result.findings)


def test_failed_profile_preserves_keyed_verdict(adapter: DuckDBAdapter) -> None:
    from unittest.mock import patch

    from sameout.common.errors import UnverifiedError

    execute = adapter.execute

    def stage_one_only(sql: str) -> list[dict[str, Any]]:
        if "keyed_mismatches" in sql:
            return execute(sql)
        raise UnverifiedError("profile timed out")

    with patch.object(adapter, "execute", stage_one_only):
        result = check_equivalence("SELECT 1 id", "SELECT 2 id", adapter, Config(key="id"))
    assert result.exit_code == 1
    assert result.stages_run == [1]
    assert "profile timed out" in result.message


def test_statistical_row_count_can_be_diagnostic(adapter: DuckDBAdapter) -> None:
    old = "SELECT 1 AS x"
    new = "SELECT 1 AS x UNION ALL SELECT 1"
    assert check_equivalence(old, new, adapter, Config.for_test(mode="statistical")).exit_code == 1
    cfg = Config.for_test(mode="statistical", checks=StatisticalChecks(row_count="info"), min_rows=1)
    result = check_equivalence(old, new, adapter, cfg)
    assert result.verdict == "equivalent"
    assert any(f.code == "row_count" and f.severity == "info" for f in result.findings)


def test_duckdb_duplicate_names_are_not_auto_renamed(adapter: DuckDBAdapter) -> None:
    import pytest

    from sameout.common.errors import UnverifiedError

    with pytest.raises(UnverifiedError, match="duplicate"):
        adapter.describe("SELECT 1 AS x, 2 AS x")
