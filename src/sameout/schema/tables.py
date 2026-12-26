"""Parse CREATE TABLE DDL or introspect DuckDB for fuzz schema."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb
from sqlglot import exp, parse
from sqlglot.errors import ParseError

from sameout.common.errors import UsageError
from sameout.common.model import FrozenModel
from sameout.sqlgen.dialects import classify_type


class ColumnSchema(FrozenModel):
    name: str
    sql_type: str
    kind: str
    not_null: bool = False
    unique: bool = False
    accepted_values: tuple[Any, ...] = ()


class TableSchema(FrozenModel):
    name: str
    columns: tuple[ColumnSchema, ...]

    def column(self, name: str) -> ColumnSchema | None:
        lowered = name.lower()
        for col in self.columns:
            if col.name.lower() == lowered:
                return col
        return None


def parse_schema_sql(sql: str, *, dialect: str = "duckdb") -> dict[str, TableSchema]:
    try:
        statements = parse(sql, read=dialect)
    except ParseError as exc:
        raise UsageError(f"schema SQL parse error: {exc}") from exc
    tables: dict[str, TableSchema] = {}
    for stmt in statements:
        if stmt is None or not isinstance(stmt, exp.Create):
            continue
        kind = (stmt.args.get("kind") or "").upper()
        if kind != "TABLE":
            continue
        schema = stmt.this
        if not isinstance(schema, exp.Schema):
            raise UsageError("CREATE TABLE is missing a column list")
        table_expr = schema.this
        table_name = table_expr.name if isinstance(table_expr, exp.Table) else schema.this.name
        columns: list[ColumnSchema] = []
        for node in schema.expressions:
            if not isinstance(node, exp.ColumnDef):
                continue
            sql_type = node.args["kind"].sql(dialect=dialect) if node.args.get("kind") else "VARCHAR"
            columns.append(ColumnSchema(name=node.name, sql_type=sql_type, kind=classify_type(sql_type)))
        if not columns:
            raise UsageError(f"table {table_name} has no columns")
        tables[table_name.lower()] = TableSchema(name=table_name, columns=tuple(columns))
    if not tables:
        raise UsageError("schema SQL contains no CREATE TABLE statements")
    return tables


def schema_from_duckdb(db: str | Path) -> dict[str, TableSchema]:
    path = Path(db)
    if str(db) != ":memory:" and not path.exists():
        raise UsageError(f"database not found: {db}")
    try:
        con = duckdb.connect(str(db), read_only=path.exists() and path.is_file())
    except Exception as exc:  # noqa: BLE001
        raise UsageError(f"cannot open DuckDB database {db}: {exc}") from exc
    try:
        rows = con.execute(
            """
            SELECT table_name, column_name, data_type
            FROM information_schema.columns
            WHERE table_schema NOT IN ('information_schema', 'pg_catalog')
            ORDER BY table_name, ordinal_position
            """
        ).fetchall()
    finally:
        con.close()
    grouped: dict[str, list[ColumnSchema]] = {}
    names: dict[str, str] = {}
    for table_name, column_name, data_type in rows:
        key = str(table_name).lower()
        names[key] = str(table_name)
        grouped.setdefault(key, []).append(
            ColumnSchema(name=str(column_name), sql_type=str(data_type), kind=classify_type(str(data_type)))
        )
    if not grouped:
        raise UsageError(f"no tables found in {db}")
    return {
        key: TableSchema(name=names[key], columns=tuple(cols)) for key, cols in grouped.items()
    }


def load_schema(*, schema_path: str | None, db: str | None) -> dict[str, TableSchema]:
    if schema_path:
        path = Path(schema_path)
        if not path.is_file():
            raise UsageError(f"schema file not found: {schema_path}")
        return parse_schema_sql(path.read_text(encoding="utf-8"))
    if db:
        lowered = db.strip().lower()
        if (
            lowered.startswith("postgres://")
            or lowered.startswith("postgresql://")
            or lowered.startswith("snowflake://")
        ):
            raise UsageError("fuzz schema introspection currently supports DuckDB --db paths")
        return schema_from_duckdb(db)
    raise UsageError("sameout fuzz requires --schema or --db")
