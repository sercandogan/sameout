from __future__ import annotations

import pytest

from sameout.sqlgen.compile import apply_query_scope


@pytest.mark.parametrize(
    ("dialect", "needle"),
    [
        ("duckdb", "USING SAMPLE 10%"),
        ("postgres", "TABLESAMPLE BERNOULLI (10)"),
        ("snowflake", "TABLESAMPLE BERNOULLI (10)"),
        ("bigquery", "TABLESAMPLE SYSTEM (10 PERCENT)"),
    ],
)
def test_sample_emitted_per_dialect(dialect: str, needle: str) -> None:
    sql = apply_query_scope("SELECT 1 AS x", dialect=dialect, sample=10.0)
    assert needle in sql


def test_where_is_pushed() -> None:
    sql = apply_query_scope(
        "SELECT id, amount FROM t",
        dialect="duckdb",
        where="amount > 0",
        sample=5.0,
    )
    assert "WHERE amount > 0" in sql
    assert "USING SAMPLE 5%" in sql
