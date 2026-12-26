from __future__ import annotations

import pytest
from sqlglot import parse_one

from sameout.sqlgen.compile import compile_stage1, compile_stage2, compile_stage3
from sameout.sqlgen.dialects import SUPPORTED_DIALECTS

COLS = [("order_id", "int"), ("amount", "float"), ("status", "string"), ("flag", "bool")]
OLD = "SELECT order_id, amount, status, flag FROM orders"
NEW = "SELECT order_id, amount, status, flag FROM orders WHERE amount > 1"
EDGES = {"order_id": [1.0, 10.0, 20.0], "amount": [3.0]}
TOPK = {"status": ["paid", "__NULL__"], "flag": ["T", "F"]}

NATIVE = {
    "duckdb": ("HASH(", "BIT_XOR(", "QUANTILE_CONT("),
    "postgres": ("MD5(", "BIT_XOR(", "PERCENTILE_CONT("),
    "snowflake": ("HASH(", "BITXOR_AGG(", "PERCENTILE_CONT("),
    "bigquery": ("FARM_FINGERPRINT(", "BIT_XOR(", "APPROX_QUANTILES("),
}


@pytest.mark.parametrize("dialect", SUPPORTED_DIALECTS)
def test_dialect_native_tokens_and_parse(dialect: str) -> None:
    s1 = compile_stage1(OLD, NEW, COLS, dialect=dialect, float_decimals=6)
    s2 = compile_stage2(OLD, NEW, COLS, dialect=dialect, key="order_id", topk=8)
    s3 = compile_stage3(OLD, NEW, COLS, dialect=dialect, edges=EDGES, topk_values=TOPK)
    hash_tok, xor_tok, quant_tok = NATIVE[dialect]
    assert hash_tok in s1
    assert xor_tok in s1
    assert quant_tok in s2
    for sql in (s1, s2, s3):
        parse_one(sql, read=dialect)
        assert "sameout_old" in sql
        assert "WITH" in sql


@pytest.mark.parametrize("dialect", SUPPORTED_DIALECTS)
def test_nested_cte_wrapper_parses(dialect: str) -> None:
    old = """
        WITH u AS (SELECT order_id, amount FROM orders)
        SELECT order_id, amount FROM u ORDER BY amount DESC LIMIT 3
    """
    sql = compile_stage1(
        old,
        old,
        [("order_id", "int"), ("amount", "float")],
        dialect=dialect,
        float_decimals=6,
    )
    parse_one(sql, read=dialect)
    assert "ORDER BY amount DESC LIMIT 3" in sql.replace("\n", " ")


@pytest.mark.parametrize("dialect", SUPPORTED_DIALECTS)
def test_composite_key_sql(dialect: str) -> None:
    key = ("order_id", "status")
    first = compile_stage1(OLD, NEW, COLS, dialect=dialect, key=key, float_decimals=6)
    second = compile_stage2(OLD, NEW, COLS, dialect=dialect, key=key, topk=8)
    for sql in (first, second):
        parse_one(sql, read=dialect)
