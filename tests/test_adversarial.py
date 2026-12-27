from __future__ import annotations

import math
import subprocess
from pathlib import Path

import duckdb
import pytest
from sqlglot import parse_one

from sameout.adapters.duckdb import DuckDBAdapter
from sameout.cli import main
from sameout.common.errors import UsageError
from sameout.config.settings import Config
from sameout.engine.check import check_equivalence
from sameout.engine.stats import (
    benjamini_hochberg,
    bin_counts,
    binned_ks,
    jensen_shannon,
    psi,
    quantile_edges,
)
from sameout.fuzz.analyze import analyze_queries
from sameout.fuzz.search import fuzz_equivalence
from sameout.git.repo import list_sql_changes, validate_git_ref
from sameout.sqlgen.compile import compile_stage1, compile_stage2, compile_stage3
from sameout.sqlgen.dialects import SUPPORTED_DIALECTS, quote_ident


def _adapter() -> tuple[duckdb.DuckDBPyConnection, DuckDBAdapter]:
    con = duckdb.connect(":memory:")
    return con, DuckDBAdapter(":memory:", connection=con, timeout_s=30)


def test_cte_name_collisions_are_identical() -> None:
    con, adapter = _adapter()
    try:
        con.execute("CREATE TABLE orders AS SELECT 1 AS order_id, 10.0 AS amount")
        same_name = check_equivalence(
            "WITH base AS (SELECT order_id, amount FROM orders) SELECT * FROM base",
            "WITH base AS (SELECT order_id, amount FROM orders) SELECT order_id, amount FROM base",
            adapter,
            Config(preset="exact"),
        )
        assert same_name.verdict == "identical"
        internal = check_equivalence(
            "WITH sameout_old AS (SELECT order_id FROM orders) SELECT * FROM sameout_old",
            "WITH sameout_new AS (SELECT order_id FROM orders) SELECT order_id FROM sameout_new",
            adapter,
            Config(preset="exact"),
        )
        assert internal.verdict == "identical"
        con.execute("CREATE TABLE sameout_old AS SELECT 7 AS id")
        shadowed = check_equivalence(
            "SELECT id FROM sameout_old",
            "SELECT id FROM sameout_old",
            adapter,
            Config(preset="exact"),
        )
        assert shadowed.verdict == "identical"
        assert shadowed.rows["old_n"] == 1
    finally:
        adapter.close()
        con.close()


def test_quoted_reserved_and_mixed_case_identifiers() -> None:
    con, adapter = _adapter()
    try:
        con.execute(
            'CREATE TABLE "weird orders" AS SELECT 1 AS "order id", 2 AS "select", 3 AS "TotalAmount"'
        )
        sql = 'SELECT "order id", "select", "TotalAmount" FROM "weird orders"'
        same = check_equivalence(sql, sql, adapter, Config(key="order id"))
        assert same.verdict == "identical"
        changed = check_equivalence(
            sql,
            'SELECT "order id", "select", "TotalAmount" + 1 AS "TotalAmount" FROM "weird orders"',
            adapter,
            Config(key="order id"),
        )
        assert changed.verdict == "changed"
    finally:
        adapter.close()
        con.close()


def test_set_operations_qualify_and_select_star_order() -> None:
    con, adapter = _adapter()
    try:
        con.execute("CREATE TABLE t AS SELECT i AS id, i AS v FROM range(1, 6) r(i)")
        union = check_equivalence(
            "SELECT id FROM t WHERE id <= 2 UNION SELECT id FROM t WHERE id = 1",
            "SELECT id FROM t WHERE id <= 2",
            adapter,
            Config(preset="exact"),
        )
        assert union.verdict == "identical"
        union_all = check_equivalence(
            "SELECT id FROM t WHERE id <= 2 UNION ALL SELECT id FROM t WHERE id = 1",
            "SELECT id FROM t WHERE id <= 2 UNION SELECT id FROM t WHERE id = 1",
            adapter,
            Config(preset="exact"),
        )
        assert union_all.verdict == "changed"
        intersect = check_equivalence(
            "SELECT id FROM t INTERSECT SELECT id FROM t WHERE id < 3",
            "SELECT id FROM t WHERE id < 3",
            adapter,
            Config(preset="exact"),
        )
        assert intersect.verdict == "identical"
        except_ = check_equivalence(
            "SELECT id FROM t EXCEPT SELECT id FROM t WHERE id > 2",
            "SELECT id FROM t WHERE id <= 2",
            adapter,
            Config(preset="exact"),
        )
        assert except_.verdict == "identical"
        qualify = check_equivalence(
            "SELECT id, v FROM t QUALIFY ROW_NUMBER() OVER (ORDER BY id) = 1",
            "SELECT id, v FROM (SELECT id, v, ROW_NUMBER() OVER (ORDER BY id) AS rn FROM t) s WHERE rn = 1",
            adapter,
            Config(preset="exact"),
        )
        assert qualify.verdict == "identical"
        reordered = check_equivalence("SELECT * FROM t", "SELECT v, id FROM t", adapter, Config(preset="exact"))
        assert reordered.verdict == "changed"
        assert any(item.change == "order" for item in reordered.schema_changes)
    finally:
        adapter.close()
        con.close()


def test_semicolon_comments_and_multi_statement_exit_codes(tmp_path: Path) -> None:
    db = tmp_path / "db.duckdb"
    con = duckdb.connect(str(db))
    con.execute("CREATE TABLE t AS SELECT 1 AS x")
    con.close()
    old = tmp_path / "old.sql"
    new = tmp_path / "new.sql"
    old.write_text("SELECT x FROM t; -- trail\n", encoding="utf-8")
    new.write_text("/* lead */ SELECT x FROM t;\n", encoding="utf-8")
    assert main(["query", "--old", str(old), "--new", str(new), "--db", str(db)]) == 0
    old.write_text("SELECT x FROM t; SELECT x FROM t\n", encoding="utf-8")
    new.write_text("SELECT x FROM t\n", encoding="utf-8")
    assert main(["query", "--old", str(old), "--new", str(new), "--db", str(db)]) == 3
    old.write_text("SELECT x FROM t; DROP TABLE t\n", encoding="utf-8")
    assert main(["query", "--old", str(old), "--new", str(new), "--db", str(db)]) == 3
    con = duckdb.connect(str(db), read_only=True)
    try:
        assert con.execute("SELECT COUNT(*) FROM t").fetchone() == (1,)
    finally:
        con.close()


@pytest.mark.parametrize("dialect", SUPPORTED_DIALECTS)
def test_hostile_identifiers_are_quoted(dialect: str) -> None:
    names = ["order id", "select", "TotalAmount", 'a"b', "a'; DROP TABLE t; --"]
    cols = [(name, "string") for name in names]
    sql = compile_stage2(
        "SELECT 1 AS x",
        "SELECT 1 AS x",
        cols,
        dialect=dialect,
        key='a"b',
        topk=5,
    )
    parse_one(sql, read=dialect)
    for name in names:
        assert quote_ident(name, dialect) in sql
    assert quote_ident('a"b', dialect) in sql
    stage1 = compile_stage1("SELECT 1 AS x", "SELECT 1 AS x", cols, dialect=dialect, float_decimals=6)
    stage3 = compile_stage3(
        "SELECT 1 AS x",
        "SELECT 1 AS x",
        cols,
        dialect=dialect,
        edges={},
        topk_values={name: ["paid"] for name in names},
    )
    parse_one(stage1, read=dialect)
    parse_one(stage3, read=dialect)
    if dialect == "bigquery":
        assert quote_ident("a`b", dialect) == "`a\\`b`"


def test_stats_reference_cases() -> None:
    assert psi([10, 20, 30], [10, 20, 30]) == 0.0
    expected = 0.0
    eps = 1e-6
    left = [max(50 / 100, eps), max(50 / 100, eps)]
    right = [max(10 / 100, eps), max(90 / 100, eps)]
    for p, q in zip(left, right, strict=True):
        expected += (q - p) * math.log(q / p)
    assert psi([50, 50], [10, 90]) == pytest.approx(expected)
    assert binned_ks([10, 0], [0, 10]) == 1.0
    assert binned_ks([4, 4], [4, 4]) == 0.0
    assert benjamini_hochberg([0.01, 0.04, 0.03, 0.005]) == pytest.approx([0.02, 0.04, 0.04, 0.02])
    assert jensen_shannon({"a": 1.0}, {"a": 1.0}) == 0.0
    disjoint = jensen_shannon({"a": 1.0}, {"b": 1.0})
    assert disjoint == pytest.approx(math.log(2), abs=2e-4)
    assert bin_counts([3.0, 3.0, 3.0], [3.0]) == [3, 0]
    assert bin_counts([3.0, 4.0], [3.0]) == [1, 1]
    assert quantile_edges([5.0]) == [5.0]
    assert quantile_edges([0.0, 0.0, 0.0]) == [0.0]


def test_engine_detects_mean_variance_and_degenerate_shifts() -> None:
    con, adapter = _adapter()
    try:
        con.execute("CREATE TABLE tiny AS SELECT 1 AS id, 0.0 AS x")
        tiny_same = check_equivalence(
            "SELECT id, x FROM tiny", "SELECT id, x FROM tiny", adapter, Config(preset="exact")
        )
        tiny_shift = check_equivalence(
            "SELECT id, x FROM tiny", "SELECT id, x + 1 AS x FROM tiny", adapter, Config(preset="exact")
        )
        assert tiny_same.verdict == "identical"
        assert tiny_shift.verdict == "changed"
        con.execute("CREATE TABLE zeros AS SELECT i AS id, 0.0 AS x FROM range(8) r(i)")
        zeros = check_equivalence(
            "SELECT id, x FROM zeros", "SELECT id, 1.0 AS x FROM zeros", adapter, Config(preset="exact")
        )
        assert zeros.verdict == "changed"
        con.execute("CREATE TABLE disc AS SELECT i AS id, (i % 3) AS x FROM range(30) r(i)")
        disc = check_equivalence(
            "SELECT id, x FROM disc", "SELECT id, x + 1 AS x FROM disc", adapter, Config(preset="exact")
        )
        assert disc.verdict == "changed"
        con.execute("CREATE TABLE mean AS SELECT i AS id, CAST(i AS DOUBLE) AS x FROM range(1, 41) r(i)")
        mean = check_equivalence(
            "SELECT id, x FROM mean", "SELECT id, x + 10 AS x FROM mean", adapter, Config(preset="exact")
        )
        assert mean.verdict == "changed"
        assert check_equivalence(
            "SELECT id, x FROM mean",
            "SELECT id, x * 2 AS x FROM mean",
            adapter,
            Config(preset="exact"),
        ).verdict == "changed"
        con.execute(
            """
            CREATE TABLE heavy AS
            SELECT i AS id,
                   CASE WHEN i = 40 THEN 100000.0 ELSE CAST(i AS DOUBLE) END AS x
            FROM range(1, 41) r(i)
            """
        )
        heavy = check_equivalence(
            "SELECT id, x FROM heavy", "SELECT id, x + 10 AS x FROM heavy", adapter, Config(preset="exact")
        )
        assert heavy.verdict == "changed"
        con.execute("CREATE TABLE pair AS SELECT * FROM (VALUES (0, 0.0), (0, 10.0)) t(k, x)")
        pair = check_equivalence(
            "SELECT k, x FROM pair", "SELECT k, x + 1 AS x FROM pair", adapter, Config(preset="exact")
        )
        assert pair.verdict == "changed"
    finally:
        adapter.close()
        con.close()


HARD_SCHEMA = """
CREATE TABLE customers (customer_id INTEGER, region VARCHAR);
CREATE TABLE orders (order_id INTEGER, customer_id INTEGER, amount DOUBLE, status VARCHAR, ordered_at DATE);
CREATE TABLE items (item_id INTEGER, order_id INTEGER, qty INTEGER);
"""


def test_fuzz_hard_sql_is_deterministic_and_minimal(tmp_path: Path) -> None:
    schema = tmp_path / "schema.sql"
    schema.write_text(HARD_SCHEMA, encoding="utf-8")
    cases = [
        (
            """
            SELECT o.order_id, c.region, i.qty
            FROM orders o
            JOIN customers c ON c.customer_id = o.customer_id
            JOIN items i ON i.order_id = o.order_id
            WHERE c.region = 'west'
            """,
            """
            SELECT o.order_id, c.region, i.qty
            FROM orders o
            JOIN customers c ON c.customer_id = o.customer_id
            JOIN items i ON i.order_id = o.order_id
            WHERE c.region IN ('west', 'east')
            """,
        ),
        (
            "SELECT order_id FROM orders WHERE ordered_at >= DATE '2024-06-01'",
            "SELECT order_id FROM orders WHERE ordered_at > DATE '2024-06-01'",
        ),
        (
            "SELECT order_id FROM orders WHERE status IN ('paid')",
            "SELECT order_id FROM orders WHERE status IN ('paid', 'refund')",
        ),
        (
            "SELECT order_id, CASE WHEN status = 'paid' THEN 1 ELSE 0 END AS flag FROM orders",
            "SELECT order_id, CASE WHEN status IN ('paid', 'refund') THEN 1 ELSE 0 END AS flag FROM orders",
        ),
        (
            "SELECT status, COUNT(*) AS n FROM orders GROUP BY status HAVING COUNT(*) >= 1",
            "SELECT status, COUNT(*) AS n FROM orders GROUP BY status HAVING COUNT(*) >= 2",
        ),
        (
            """
            SELECT o.order_id, c.region
            FROM orders o
            JOIN customers c USING (customer_id)
            WHERE c.region = 'west'
            """,
            """
            SELECT o.order_id, c.region
            FROM orders o
            JOIN customers c USING (customer_id)
            WHERE c.region = 'east'
            """,
        ),
    ]
    for old, new in cases:
        first = fuzz_equivalence(old, new, schema_path=str(schema), max_examples=40, seed=0, timeout_s=20)
        second = fuzz_equivalence(old, new, schema_path=str(schema), max_examples=40, seed=0, timeout_s=20)
        assert first.verdict == "changed", (old, first.verdict, first.message, first.examples_run)
        assert first.counterexample is not None
        assert first.counterexample == second.counterexample
        total_rows = sum(len(rows) for rows in first.counterexample["tables"].values())
        assert 1 <= total_rows <= 6


def test_analyze_join_using_and_case_literals() -> None:
    hints = analyze_queries(
        "SELECT CASE WHEN status = 'paid' THEN 1 ELSE 0 END AS flag FROM orders JOIN customers USING (customer_id)",
        "SELECT order_id FROM orders WHERE ordered_at >= DATE '2024-06-01'",
    )
    assert "customer_id" in hints.join_columns
    assert "paid" in hints.literals.get("status", [])
    assert "2024-06-01" in hints.literals.get("ordered_at", [])


def test_git_ref_flag_injection_is_rejected(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "dev@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "dev"], cwd=repo, check=True)
    (repo / "q.sql").write_text("SELECT 1 AS x\n", encoding="utf-8")
    subprocess.run(["git", "add", "q.sql"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=repo, check=True, capture_output=True)
    target = tmp_path / "pwn"
    with pytest.raises(UsageError, match="invalid git ref"):
        validate_git_ref("--output=" + str(target))
    with pytest.raises(UsageError, match="invalid git ref"):
        list_sql_changes("--output=" + str(target), cwd=repo)
    assert not target.exists()
    with pytest.raises(UsageError, match="invalid git ref"):
        list_sql_changes("-n", cwd=repo)
