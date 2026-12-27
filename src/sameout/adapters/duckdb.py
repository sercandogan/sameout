"""Read-only DuckDB adapter for .duckdb files and Parquet/CSV fixtures."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import duckdb

from sameout.common.errors import UnverifiedError, UsageError
from sameout.sqlgen.safety import strip_sql

_TABLE_SUFFIXES = {".parquet", ".csv", ".tsv", ".json"}


class DuckDBAdapter:
    dialect = "duckdb"
    supports_temporary = True

    def __init__(
        self,
        db: str | Path,
        *,
        timeout_s: float = 30.0,
        connection: duckdb.DuckDBPyConnection | None = None,
    ) -> None:
        self.timeout_s = timeout_s
        self._owns = connection is None
        if connection is not None:
            self._conn = connection
            return
        path = Path(db)
        if str(db) == ":memory:":
            self._conn = duckdb.connect(":memory:")
            return
        if path.is_dir():
            self._conn = duckdb.connect(":memory:")
            self._register_directory(path)
            return
        if path.suffix.lower() in _TABLE_SUFFIXES:
            if not path.is_file():
                raise UsageError(f"fixture not found: {path}")
            self._conn = duckdb.connect(":memory:")
            self._register_file(path, path.stem)
            return
        if not path.exists():
            raise UsageError(f"database not found: {path}")
        try:
            self._conn = duckdb.connect(str(path), read_only=True)
        except Exception as exc:  # noqa: BLE001
            raise UsageError(f"cannot open DuckDB database {path}: {exc}") from exc

    def _register_directory(self, directory: Path) -> None:
        files = sorted(
            p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in _TABLE_SUFFIXES
        )
        if not files:
            raise UsageError(f"no Parquet/CSV/JSON fixtures in {directory}")
        for file in files:
            self._register_file(file, file.stem)

    def _register_file(self, file: Path, table: str) -> None:
        ident = '"' + table.replace('"', '""') + '"'
        suffix = file.suffix.lower()
        literal = str(file).replace("'", "''")
        if suffix == ".parquet":
            sql = f"CREATE VIEW {ident} AS SELECT * FROM read_parquet('{literal}')"
        elif suffix == ".json":
            sql = f"CREATE VIEW {ident} AS SELECT * FROM read_json_auto('{literal}')"
        elif suffix == ".tsv":
            sql = (
                f"CREATE VIEW {ident} AS SELECT * FROM read_csv_auto('{literal}', delim='\\t')"
            )
        else:
            sql = f"CREATE VIEW {ident} AS SELECT * FROM read_csv_auto('{literal}')"
        self._conn.execute(sql)

    def prefers_temporary(self, query: str) -> bool:
        """Only stage large aggregations with a much smaller estimated output."""
        try:
            row = self._run(f"EXPLAIN (FORMAT JSON) {query}").fetchone()
            if not row:
                return False
            plan = json.loads(row[1])[0]
            output = int(plan["extra_info"]["Estimated Cardinality"])
            pending = [plan]
            largest_scan = 0
            while pending:
                node = pending.pop()
                pending.extend(node["children"])
                if node["name"].strip().endswith("SCAN"):
                    largest_scan = max(largest_scan, int(node["extra_info"]["Estimated Cardinality"]))
            return largest_scan >= 1_000_000 and 0 < output <= min(100_000, largest_scan // 8)
        except (ValueError, KeyError, TypeError, IndexError):
            return False  # Unknown estimates or a different plan format.
        except UnverifiedError as exc:
            # Older DuckDB releases may lack JSON plans. Never retry a timeout.
            if "timed out" in str(exc):
                raise
            return False

    def execute(self, sql: str) -> list[dict[str, Any]]:
        result = self._run(sql)
        columns = [d[0] for d in result.description]
        rows = result.fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            item: dict[str, Any] = {}
            for name, value in zip(columns, row, strict=True):
                item[str(name)] = _normalize_value(value)
            out.append(item)
        return out

    def describe(self, sql: str) -> list[tuple[str, str]]:
        # Wrapping a SELECT auto-renames duplicate aliases before we can reject them.
        result = self._run(f"DESCRIBE {strip_sql(sql)}")
        described = [(str(row[0]), str(row[1])) for row in result.fetchall()]
        names = [name.casefold() for name, _ in described]
        if len(names) != len(set(names)):
            raise UnverifiedError("query output has duplicate column names")
        return described

    def close(self) -> None:
        if self._owns:
            self._conn.close()

    def _run(self, sql: str) -> Any:
        timer: threading.Timer | None = None
        if self.timeout_s and self.timeout_s > 0:
            timer = threading.Timer(self.timeout_s, self._conn.interrupt)
            timer.daemon = True
            timer.start()
        try:
            return self._conn.execute(sql)
        except Exception as exc:  # noqa: BLE001
            message = str(exc).lower()
            if "interrupt" in message or "timeout" in message:
                raise UnverifiedError(f"query timed out after {self.timeout_s}s") from exc
            raise UnverifiedError(f"DuckDB execution failed: {exc}") from exc
        finally:
            if timer is not None:
                timer.cancel()


def _normalize_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
    if hasattr(value, "as_py"):
        return _normalize_value(value.as_py())
    return value
