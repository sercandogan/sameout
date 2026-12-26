from __future__ import annotations

import pytest

from sameout.common.errors import UnverifiedError
from sameout.sqlgen.safety import find_nondeterministic, guard_sql, parse_query, strip_sql


def test_select_and_with_allowed() -> None:
    parse_query("SELECT 1 AS a", "duckdb")
    parse_query("WITH x AS (SELECT 1 AS a) SELECT * FROM x", "duckdb")
    parse_query("SELECT 1 UNION SELECT 2", "duckdb")


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE t",
        "DELETE FROM t",
        "UPDATE t SET a = 1",
        "INSERT INTO t VALUES (1)",
        "CREATE TABLE t (a INT)",
        "ALTER TABLE t ADD COLUMN x INT",
        "TRUNCATE TABLE t",
        "SELECT * INTO t FROM u",
        "COPY t FROM 'f.csv'",
        "MERGE INTO t USING s ON t.id = s.id WHEN MATCHED THEN UPDATE SET a = 1",
    ],
)
def test_write_statements_refused(sql: str) -> None:
    with pytest.raises(UnverifiedError):
        guard_sql(sql, "duckdb", allow_nondeterministic=False)


def test_multiple_statements_are_unverified() -> None:
    with pytest.raises(UnverifiedError, match="exactly one SQL statement"):
        parse_query("SELECT 1; SELECT 2", "duckdb")
    with pytest.raises(UnverifiedError):
        guard_sql("SELECT 1; DROP TABLE t", "duckdb", allow_nondeterministic=False)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1; -- trail",
        "SELECT 1; /* trail */",
        "SELECT 1;;",
        "-- lead\nSELECT 1;",
        "/* lead */ SELECT 1;",
        "SELECT ';' AS x;",
        'SELECT "a;b" FROM t;',
    ],
)
def test_strip_sql_trailing_trivia(sql: str) -> None:
    tree = parse_query(sql, "duckdb")
    assert tree is not None
    assert not strip_sql(sql).endswith(";")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT NOW() AS t",
        "SELECT CURRENT_TIMESTAMP AS t",
        "SELECT CURRENT_DATE AS d",
        "SELECT RANDOM() AS r",
        "SELECT UUID() AS u",
        "SELECT GEN_RANDOM_UUID() AS u",
    ],
)
def test_nondeterministic_flagged(sql: str) -> None:
    tree = parse_query(sql, "duckdb")
    assert find_nondeterministic(tree)
    with pytest.raises(UnverifiedError):
        guard_sql(sql, "duckdb", allow_nondeterministic=False)
    guard_sql(sql, "duckdb", allow_nondeterministic=True)
