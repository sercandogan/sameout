from __future__ import annotations

from pathlib import Path

from sameout.cli import main
from sameout.fuzz.analyze import analyze_queries
from sameout.fuzz.search import fuzz_equivalence
from sameout.schema.tables import parse_schema_sql

SCHEMA = """
CREATE TABLE orders (
  order_id INTEGER,
  amount DOUBLE,
  status VARCHAR
);
CREATE TABLE items (
  item_id INTEGER,
  order_id INTEGER
);
"""


def test_parse_schema_and_hints() -> None:
    tables = parse_schema_sql(SCHEMA)
    assert set(tables) == {"orders", "items"}
    hints = analyze_queries(
        "SELECT o.order_id FROM orders o JOIN items i ON i.order_id = o.order_id WHERE o.status = 'paid'",
        "SELECT order_id FROM orders WHERE status = 'paid' AND amount > 10",
    )
    assert "orders" in hints.tables
    assert "order_id" in hints.join_columns
    assert "paid" in hints.literals.get("status", [])
    assert 10 in hints.literals.get("amount", [])


def test_fuzz_finds_and_shrinks_counterexample(tmp_path: Path) -> None:
    schema = tmp_path / "schema.sql"
    schema.write_text(SCHEMA, encoding="utf-8")
    result = fuzz_equivalence(
        "SELECT order_id, amount FROM orders WHERE status = 'paid'",
        "SELECT order_id, amount FROM orders WHERE status = 'paid' AND amount > 10",
        schema_path=str(schema),
        max_examples=40,
        seed=0,
        timeout_s=20,
    )
    assert result.verdict == "changed"
    assert result.exit_code == 1
    assert result.counterexample is not None
    rows = result.counterexample["tables"]["orders"]
    assert 1 <= len(rows) <= 3


def test_fuzz_equivalent_queries_match(tmp_path: Path) -> None:
    schema = tmp_path / "schema.sql"
    schema.write_text(SCHEMA, encoding="utf-8")
    result = fuzz_equivalence(
        "SELECT order_id FROM orders WHERE status = 'paid'",
        "WITH paid AS (SELECT order_id, status FROM orders) SELECT order_id FROM paid WHERE status = 'paid'",
        schema_path=str(schema),
        max_examples=25,
        seed=1,
        timeout_s=20,
    )
    assert result.verdict == "identical"
    assert result.exit_code == 0


def test_fuzz_nondeterministic_unverified(tmp_path: Path) -> None:
    schema = tmp_path / "schema.sql"
    schema.write_text(SCHEMA, encoding="utf-8")
    result = fuzz_equivalence(
        "SELECT NOW() AS t",
        "SELECT NOW() AS t",
        schema_path=str(schema),
        max_examples=5,
        seed=0,
    )
    assert result.verdict == "unverified"
    assert result.exit_code == 3


def test_fuzz_cli_json(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    schema = tmp_path / "schema.sql"
    schema.write_text(SCHEMA, encoding="utf-8")
    old = tmp_path / "old.sql"
    new = tmp_path / "new.sql"
    old.write_text("SELECT order_id FROM orders\n", encoding="utf-8")
    new.write_text(
        "SELECT o.order_id FROM orders o JOIN items i ON i.order_id = o.order_id\n",
        encoding="utf-8",
    )
    code = main(
        [
            "fuzz",
            "--old",
            str(old),
            "--new",
            str(new),
            "--schema",
            str(schema),
            "--max-examples",
            "40",
            "--seed",
            "0",
            "--format",
            "json",
        ]
    )
    assert code == 1
    out = capsys.readouterr().out
    assert '"verdict": "changed"' in out
    assert "counterexample" in out


def test_no_successful_fuzz_comparisons_is_unverified() -> None:
    result = fuzz_equivalence(
        "SELECT order_id FROM orders",
        "SELECT missing_column FROM orders",
        schema=parse_schema_sql(SCHEMA),
        max_examples=2,
    )
    assert result.exit_code == 3
    assert "missing_column" in result.message


def test_empty_input_cannot_hide_query_execution_error() -> None:
    result = fuzz_equivalence(
        "SELECT id FROM t", "SELECT CAST('bad' AS INTEGER) AS id FROM t",
        schema=parse_schema_sql("CREATE TABLE t(id INTEGER NOT NULL)"), max_examples=10,
    )
    assert result.exit_code == 3
    assert "bad" in result.message
