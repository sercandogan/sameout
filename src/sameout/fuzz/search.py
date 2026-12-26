"""Hypothesis schema-driven counterexample finder for SQL equivalence."""

from __future__ import annotations

import math
import random
import time
from collections import Counter
from datetime import date, datetime
from typing import Any

import duckdb
from hypothesis import HealthCheck, Phase, find, settings
from hypothesis import strategies as st
from hypothesis.errors import NoSuchExample, Unsatisfiable
from pydantic import Field

from sameout.common.canonical import canonicalize
from sameout.common.errors import UnverifiedError
from sameout.common.model import SameoutModel
from sameout.engine.models import EXIT_CHANGED, EXIT_OK, EXIT_UNVERIFIED, Verdict
from sameout.fuzz.analyze import QueryHints, analyze_queries
from sameout.schema.tables import ColumnSchema, TableSchema, load_schema
from sameout.sqlgen.safety import guard_sql, strip_sql

MAX_ROWS = 8


class FuzzResult(SameoutModel):
    verdict: Verdict
    examples_run: int
    seed: int
    max_examples: int
    counterexample: dict[str, Any] | None = None
    message: str = ""
    hints: dict[str, Any] = Field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "examples_run": self.examples_run,
            "hints": self.hints,
            "max_examples": self.max_examples,
            "seed": self.seed,
            "verdict": self.verdict,
        }
        if self.counterexample is not None:
            payload["counterexample"] = self.counterexample
        if self.message:
            payload["message"] = self.message
        return payload

    @property
    def exit_code(self) -> int:
        if self.verdict in {"identical", "equivalent"}:
            return EXIT_OK
        if self.verdict == "changed":
            return EXIT_CHANGED
        return EXIT_UNVERIFIED


def fuzz_equivalence(
    old_sql: str,
    new_sql: str,
    *,
    schema_path: str | None = None,
    db: str | None = None,
    schema: dict[str, TableSchema] | None = None,
    max_examples: int = 50,
    seed: int = 0,
    timeout_s: float = 30.0,
    allow_nondeterministic: bool = False,
) -> FuzzResult:
    try:
        guard_sql(old_sql, "duckdb", allow_nondeterministic=allow_nondeterministic)
        guard_sql(new_sql, "duckdb", allow_nondeterministic=allow_nondeterministic)
    except UnverifiedError as exc:
        return FuzzResult(
            verdict="unverified",
            examples_run=0,
            seed=seed,
            max_examples=max_examples,
            message=str(exc),
        )
    tables = schema if schema is not None else load_schema(schema_path=schema_path, db=db)
    tables = _unique_tables(tables)
    hints = analyze_queries(old_sql, new_sql, dialect="duckdb")
    referenced = hints.tables or set(tables)
    active = {name: tables[name] for name in tables if name in referenced or not hints.tables}
    if not active:
        active = tables
    probes = _probe_databases(active, hints)
    generated = _database_strategy(active, hints)
    strategy: st.SearchStrategy[dict[str, list[dict[str, Any]]]] = (
        st.one_of(*[st.just(probe) for probe in probes], generated) if probes else generated
    )
    deadline = time.monotonic() + max(0.1, timeout_s)
    examples_run = 0
    successful = 0
    last_error: str | None = None
    probe_hit: dict[str, list[dict[str, Any]]] | None = None

    def differs(data: dict[str, list[dict[str, Any]]]) -> bool:
        nonlocal examples_run, successful, last_error
        if time.monotonic() > deadline:
            raise UnverifiedError(f"fuzz timed out after {timeout_s}s")
        examples_run += 1
        try:
            old_rows, new_rows = _execute_pair(active, data, old_sql, new_sql)
        except UnverifiedError:
            raise
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)
            return False
        successful += 1
        return _multiset(old_rows) != _multiset(new_rows)

    for probe in probes:
        try:
            if differs(probe):
                probe_hit = probe
                break
        except UnverifiedError as exc:
            return FuzzResult(
                verdict="unverified",
                examples_run=examples_run,
                seed=seed,
                max_examples=max_examples,
                message=str(exc),
                hints=_hints_dict(hints),
            )

    try:
        found = find(
            strategy,
            differs,
            settings=settings(
                max_examples=max(1, max_examples),
                database=None,
                deadline=None,
                phases=(Phase.generate, Phase.shrink),
                suppress_health_check=list(HealthCheck),
            ),
            random=random.Random(seed),
        )
    except UnverifiedError as exc:
        if probe_hit is not None:
            found = probe_hit
        else:
            return FuzzResult(
                verdict="unverified",
                examples_run=examples_run,
                seed=seed,
                max_examples=max_examples,
                message=str(exc),
                hints=_hints_dict(hints),
            )
    except (NoSuchExample, Unsatisfiable):
        if probe_hit is not None:
            found = probe_hit
        elif successful == 0 or last_error is not None:
            return FuzzResult(
                verdict="unverified",
                examples_run=examples_run,
                seed=seed,
                max_examples=max_examples,
                message=f"fuzz completed {successful}/{examples_run} comparisons: {last_error or 'no examples'}",
                hints=_hints_dict(hints),
            )
        else:
            return FuzzResult(
                verdict="identical",
                examples_run=examples_run,
                seed=seed,
                max_examples=max_examples,
                hints=_hints_dict(hints),
            )

    old_rows, new_rows = _execute_pair(active, found, old_sql, new_sql)
    counterexample = {
        "tables": {name: [_json_row(row) for row in rows] for name, rows in sorted(found.items())},
        "old_result": [_json_row_tuple(row) for row in old_rows],
        "new_result": [_json_row_tuple(row) for row in new_rows],
        "old_n": len(old_rows),
        "new_n": len(new_rows),
    }
    return FuzzResult(
        verdict="changed",
        examples_run=examples_run,
        seed=seed,
        max_examples=max_examples,
        counterexample=canonicalize(counterexample),
        hints=_hints_dict(hints),
    )


def format_fuzz_text(result: FuzzResult) -> str:
    lines = [
        f"verdict: {result.verdict}",
        f"examples_run: {result.examples_run}",
        f"seed: {result.seed}",
    ]
    if result.message:
        lines.append(f"message: {result.message}")
    if result.counterexample:
        lines.append("counterexample:")
        tables = result.counterexample.get("tables", {})
        for name, rows in tables.items():
            lines.append(f"  {name} ({len(rows)} rows):")
            if not rows:
                lines.append("    (empty)")
                continue
            cols = list(rows[0].keys())
            rendered = [[_fmt_cell(row.get(col)) for col in cols] for row in rows]
            widths = [max(len(col), *(len(item[i]) for item in rendered)) for i, col in enumerate(cols)]
            header = " | ".join(col.ljust(widths[i]) for i, col in enumerate(cols))
            rule = "-+-".join("-" * widths[i] for i in range(len(cols)))
            lines.append("    " + header)
            lines.append("    " + rule)
            for item in rendered:
                lines.append("    " + " | ".join(item[i].ljust(widths[i]) for i in range(len(cols))))
        lines.append(
            f"  old_n={result.counterexample.get('old_n')} new_n={result.counterexample.get('new_n')}"
        )
        lines.append(f"  old_result: {result.counterexample.get('old_result')}")
        lines.append(f"  new_result: {result.counterexample.get('new_result')}")
    return "\n".join(lines) + "\n"


def _database_strategy(
    tables: dict[str, TableSchema], hints: QueryHints
) -> st.SearchStrategy[dict[str, list[dict[str, Any]]]]:
    key_pool = st.lists(st.integers(min_value=1, max_value=6), min_size=2, max_size=4, unique=True)

    @st.composite
    def databases(draw: st.DrawFn) -> dict[str, list[dict[str, Any]]]:
        pool = draw(key_pool)
        join_mode = bool(hints.join_columns) or len(tables) > 1
        out: dict[str, list[dict[str, Any]]] = {}
        for table in (tables[name] for name in sorted(tables)):
            # Bias toward small non-empty tables so joins actually match, while
            # still allowing empty tables so shrinking can drop unused rows.
            if join_mode:
                n = draw(st.one_of(st.integers(min_value=1, max_value=3), st.integers(0, MAX_ROWS)))
            else:
                n = draw(st.integers(min_value=0, max_value=MAX_ROWS))
            rows: list[dict[str, Any]] = []
            for _ in range(n):
                row: dict[str, Any] = {}
                for col in table.columns:
                    row[col.name] = draw(_column_strategy(col, hints, pool))
                rows.append(row)
            out[table.name] = rows
        return out

    return databases()


def _column_strategy(
    col: ColumnSchema, hints: QueryHints, pool: list[int]
) -> st.SearchStrategy[Any]:
    name = col.name
    kind = col.kind
    literals = hints.literals.get(name.lower(), [])
    joinish = _is_join_column(name, hints)
    if col.accepted_values:
        accepted = st.sampled_from(list(col.accepted_values))
        if col.not_null or joinish:
            return accepted
        return st.one_of(accepted, accepted, accepted, st.none())
    base: st.SearchStrategy[Any]
    if kind == "int":
        choices: list[Any] = list(pool) if joinish else [0, 1, 2, 3]
        for lit in literals:
            if isinstance(lit, int) and lit not in choices:
                choices.append(lit)
        base = st.sampled_from(choices) if choices else st.integers(-5, 5)
        if not joinish:
            base = st.one_of(base, st.integers(-20, 20))
    elif kind == "float":
        choices_f: list[Any] = [0.0, 1.0, 10.0, 12.5]
        for lit in literals:
            if isinstance(lit, (int, float)) and float(lit) not in choices_f:
                choices_f.append(float(lit))
        base = st.one_of(
            st.sampled_from(choices_f),
            st.floats(min_value=-50, max_value=50, allow_nan=False, allow_infinity=False, width=32),
        )
    elif kind == "bool":
        base = st.booleans()
    elif kind == "temporal":
        dates: list[Any] = [date(2024, 1, 1), date(2024, 6, 15), date(2025, 12, 31)]
        for lit in literals:
            parsed = _as_date(lit)
            if parsed is not None and parsed not in dates:
                dates.append(parsed)
        base = st.sampled_from(dates)
    else:
        strings = ["paid", "refund", "west", "east", "a", "b"]
        for lit in literals:
            if isinstance(lit, str) and lit not in strings:
                strings.append(lit)
        if literals:
            preferred = [lit for lit in literals if isinstance(lit, str)]
            if preferred:
                base = st.one_of(st.sampled_from(preferred), st.sampled_from(strings))
            else:
                base = st.sampled_from(strings)
        else:
            base = st.sampled_from(strings)
    if joinish or col.not_null:
        # NULL join keys never match, so they hide real counterexamples.
        return base
    # Prefer concrete values so shrinking lands on readable counterexamples.
    return st.one_of(base, base, base, st.none())


def _probe_databases(
    tables: dict[str, TableSchema], hints: QueryHints
) -> list[dict[str, list[dict[str, Any]]]]:
    probes: list[dict[str, list[dict[str, Any]]]] = [{name: [] for name in tables}]
    variants = _probe_variants(hints)
    for variant in variants:
        data: dict[str, list[dict[str, Any]]] = {}
        for table in tables.values():
            row = {
                col.name: _probe_value(col, hints, variant, key=1)
                for col in table.columns
            }
            data[table.name] = [row]
        probes.append(data)
    # Two matching keys help DISTINCT / fan-out / GROUP BY cases shrink cleanly.
    two: dict[str, list[dict[str, Any]]] = {}
    for table in tables.values():
        rows = []
        for key in (1, 2):
            rows.append(
                {col.name: _probe_value(col, hints, 0, key=key) for col in table.columns}
            )
        two[table.name] = rows
    probes.append(two)
    return probes


def _probe_variants(hints: QueryHints) -> list[int]:
    widest = 1
    for values in hints.literals.values():
        widest = max(widest, len(values))
    return list(range(min(4, max(2, widest))))


def _probe_value(col: ColumnSchema, hints: QueryHints, variant: int, *, key: int) -> Any:
    literals = hints.literals.get(col.name.lower(), [])
    if col.accepted_values:
        return col.accepted_values[variant % len(col.accepted_values)]
    if _is_join_column(col.name, hints) and col.kind == "int":
        return key
    if col.unique and col.kind == "int":
        return key
    if literals:
        value = literals[variant % len(literals)]
        if col.kind == "temporal":
            parsed = _as_date(value)
            return parsed if parsed is not None else date(2024, 6, 15)
        if col.kind == "int" and isinstance(value, int):
            return value
        if col.kind == "float" and isinstance(value, (int, float)):
            return float(value)
        if col.kind == "bool" and isinstance(value, bool):
            return value
        if col.kind not in {"int", "float", "bool", "temporal"}:
            return str(value)
    if col.kind == "int":
        return key
    if col.kind == "float":
        return float(key)
    if col.kind == "bool":
        return variant % 2 == 0
    if col.kind == "temporal":
        return date(2024, 6, 15)
    defaults = ["west", "east", "paid", "refund"]
    return defaults[variant % len(defaults)]


def _is_join_column(name: str, hints: QueryHints) -> bool:
    lowered = name.lower()
    return lowered in hints.join_columns or lowered.endswith("_id") or lowered == "id"


def _as_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        text = value.strip()
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None
    return None


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _execute_pair(
    schema: dict[str, TableSchema],
    data: dict[str, list[dict[str, Any]]],
    old_sql: str,
    new_sql: str,
) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    con = duckdb.connect(":memory:")
    try:
        created: set[str] = set()
        for table in schema.values():
            key = table.name.lower()
            if key in created:
                continue
            created.add(key)
            cols = ", ".join(f"{_quote_ident(col.name)} {col.sql_type}" for col in table.columns)
            con.execute(f"CREATE TABLE {_quote_ident(table.name)} ({cols})")
            rows = data.get(table.name, [])
            if not rows:
                rows = data.get(key, [])
            if not rows:
                continue
            placeholders = ", ".join("?" for _ in table.columns)
            values = [tuple(_sql_value(row.get(col.name)) for col in table.columns) for row in rows]
            con.executemany(
                f"INSERT INTO {_quote_ident(table.name)} VALUES ({placeholders})",
                values,
            )
        old_rows = con.execute(strip_sql(old_sql)).fetchall()
        new_rows = con.execute(strip_sql(new_sql)).fetchall()
        return old_rows, new_rows
    finally:
        con.close()


def _sql_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    return value


def _multiset(rows: list[tuple[Any, ...]]) -> Counter[tuple[Any, ...]]:
    return Counter(_normalize_row(row) for row in rows)


def _normalize_row(row: tuple[Any, ...]) -> tuple[Any, ...]:
    out: list[Any] = []
    for value in row:
        if isinstance(value, float):
            if math.isnan(value):
                out.append("NaN")
            elif math.isinf(value):
                out.append("+Inf" if value > 0 else "-Inf")
            else:
                out.append(round(value, 6))
        elif isinstance(value, datetime):
            out.append(value.isoformat(sep=" "))
        elif isinstance(value, date):
            out.append(value.isoformat())
        else:
            out.append(value)
    return tuple(out)


def _json_row(row: dict[str, Any]) -> dict[str, Any]:
    return {key: _json_cell(value) for key, value in row.items()}


def _json_row_tuple(row: tuple[Any, ...]) -> list[Any]:
    return [_json_cell(value) for value in row]


def _json_cell(value: Any) -> Any:
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def _fmt_cell(value: Any) -> str:
    if value is None:
        return "NULL"
    return str(value)


def _unique_tables(tables: dict[str, TableSchema]) -> dict[str, TableSchema]:
    out: dict[str, TableSchema] = {}
    seen: set[str] = set()
    for table in tables.values():
        key = table.name.lower()
        if key in seen:
            continue
        seen.add(key)
        out[key] = table
    return out


def _hints_dict(hints: QueryHints) -> dict[str, Any]:
    return {
        "join_columns": sorted(hints.join_columns),
        "literals": {key: hints.literals[key] for key in sorted(hints.literals)},
        "tables": sorted(hints.tables),
    }
