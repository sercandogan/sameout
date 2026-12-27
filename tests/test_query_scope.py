import pytest
from sqlglot import parse_one

from sameout.common.errors import UsageError
from sameout.sqlgen.compile import apply_query_scope
from sameout.sqlgen.dialects import SUPPORTED_DIALECTS


@pytest.mark.parametrize("dialect", SUPPORTED_DIALECTS)
def test_sample_emitted_per_dialect(dialect):
    sql = apply_query_scope(
        "SELECT id, amount FROM t", dialect=dialect, sample=10, sample_by=("id", "amount"), where="amount > 0"
    )
    parse_one(sql, read=dialect)
    assert "MOD(" in sql and "amount > 0" in sql and "SAMPLE" not in sql


def test_partial_sample_needs_stable_columns():
    with pytest.raises(UsageError, match="sample-by"):
        apply_query_scope("SELECT 1", dialect="duckdb", sample=5)
    assert apply_query_scope("SELECT 1", dialect="duckdb", sample=100) == "SELECT 1"
