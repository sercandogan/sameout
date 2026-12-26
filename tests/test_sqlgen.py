from __future__ import annotations

import pytest
from sqlglot import parse_one

from sameout.sqlgen.compile import compile_emit_sql, compile_stage1, compile_stage2, compile_stage3
from sameout.sqlgen.dialects import SUPPORTED_DIALECTS

COLS = [("order_id", "int"), ("amount", "float"), ("status", "string")]
OLD = "SELECT order_id, amount, status FROM orders"
NEW = "SELECT order_id, amount, status FROM orders WHERE amount > 1"
EDGES = {"order_id": [1.0, 30.0, 60.0, 90.0, 120.0], "amount": [10.0, 15.0, 20.0, 27.0]}
TOPK = {"status": ["paid", "refund", "__NULL__"]}


@pytest.mark.parametrize("dialect", SUPPORTED_DIALECTS)
def test_stage_sql_parses(dialect: str) -> None:
    s1 = compile_stage1(OLD, NEW, COLS, dialect=dialect, float_decimals=6)
    s2 = compile_stage2(OLD, NEW, COLS, dialect=dialect, key="order_id", topk=10)
    s3 = compile_stage3(OLD, NEW, COLS, dialect=dialect, edges=EDGES, topk_values=TOPK)
    for sql in (s1, s2, s3):
        parse_one(sql, read=dialect)
        assert "sameout_old" in sql
        assert "sameout_new" in sql
        lowered = sql.lower()
        assert "insert " not in lowered
        assert "delete " not in lowered


@pytest.mark.parametrize("dialect", SUPPORTED_DIALECTS)
def test_emit_sql_parses(dialect: str) -> None:
    text = compile_emit_sql(
        OLD, NEW, None, dialect=dialect, float_decimals=6, key="order_id", topk=10
    )
    assert f"dialect={dialect}" in text
    # Strip comments and parse each statement.
    chunks = []
    current: list[str] = []
    for line in text.splitlines():
        if line.startswith("--"):
            continue
        current.append(line)
        if line.strip().endswith(";"):
            chunks.append("\n".join(current).rstrip().rstrip(";"))
            current = []
    assert chunks
    for chunk in chunks:
        if chunk.strip():
            parse_one(chunk, read=dialect)


@pytest.mark.parametrize("dialect", SUPPORTED_DIALECTS)
def test_keyed_stage_counts_mismatched_groups_in_sql(dialect: str) -> None:
    sql = compile_stage1(OLD, NEW, COLS, dialect=dialect, float_decimals=2, key="order_id")
    parse_one(sql, read=dialect)
    assert "keyed_mismatches" in sql
    assert "GROUP BY" in sql


def test_unkeyed_stage_compares_multiplicities(adapter) -> None:
    old = "SELECT * FROM (VALUES (1), (1), (2)) t(id)"
    new = "SELECT * FROM (VALUES (1), (2), (2)) t(id)"
    sql = compile_stage1(old, new, [("id", "int")], dialect="duckdb", float_decimals=6)
    assert adapter.execute(sql)[0]["row_mismatches"] == 2
