"""Read-only Postgres adapter. Requires the optional extra sameout[postgres]."""

from __future__ import annotations

from typing import Any
from urllib.parse import unquote, urlparse

from sameout.common.errors import UnverifiedError, UsageError
from sameout.sqlgen.safety import strip_sql


class PostgresAdapter:
    dialect = "postgres"

    def __init__(self, dsn: str, *, timeout_s: float = 30.0) -> None:
        try:
            import psycopg  # type: ignore[import-not-found]
        except ImportError as exc:
            raise UsageError(
                "Postgres support requires the optional extra: pip install 'sameout[postgres]'"
            ) from exc
        self.timeout_s = timeout_s
        try:
            self._conn = psycopg.connect(dsn, autocommit=False)
        except Exception as exc:  # noqa: BLE001
            raise UsageError(f"cannot connect to Postgres: {_redact_dsn(str(exc), dsn)}") from exc
        timeout_ms = max(1, int(timeout_s * 1000))
        try:
            with self._conn.cursor() as cur:
                cur.execute("BEGIN READ ONLY")
                cur.execute(f"SET LOCAL statement_timeout = {timeout_ms}")
                cur.execute("SET LOCAL default_transaction_read_only = on")
        except Exception as exc:  # noqa: BLE001
            self._conn.close()
            raise UsageError(f"cannot start read-only Postgres transaction: {exc}") from exc

    def execute(self, sql: str) -> list[dict[str, Any]]:
        try:
            with self._conn.cursor() as cur:
                cur.execute(sql)
                if cur.description is None:
                    return []
                columns = [d.name for d in cur.description]
                rows = cur.fetchall()
        except Exception as exc:  # noqa: BLE001
            message = str(exc).lower()
            if "timeout" in message or "canceling statement" in message:
                raise UnverifiedError(f"query timed out after {self.timeout_s}s") from exc
            raise UnverifiedError(f"Postgres execution failed: {exc}") from exc
        out: list[dict[str, Any]] = []
        for row in rows:
            item = {columns[i]: row[i] for i in range(len(columns))}
            out.append(item)
        return out

    def describe(self, sql: str) -> list[tuple[str, str]]:
        wrapped = f"SELECT * FROM (\n{strip_sql(sql)}\n) AS sameout_schema LIMIT 0"
        try:
            with self._conn.cursor() as cur:
                cur.execute(wrapped)
                if cur.description is None:
                    return []
                described = []
                for column in cur.description:
                    info = self._conn.adapters.types.get(column.type_code)
                    type_name = info.name if info is not None else str(column.type_code)
                    described.append((column.name, type_name))
        except Exception as exc:  # noqa: BLE001
            raise UnverifiedError(f"Postgres describe failed: {exc}") from exc
        names = [n for n, _ in described]
        if len(names) != len(set(names)):
            raise UnverifiedError("query output has duplicate column names")
        return described

    def close(self) -> None:
        try:
            self._conn.rollback()
        finally:
            self._conn.close()


def _redact_dsn(message: str, dsn: str) -> str:
    redacted = message.replace(dsn, _redact_dsn_value(dsn))
    parsed = urlparse(dsn)
    if parsed.password:
        secret = unquote(parsed.password)
        if secret:
            redacted = redacted.replace(secret, "***")
            redacted = redacted.replace(parsed.password, "***")
    return redacted


def _redact_dsn_value(dsn: str) -> str:
    parsed = urlparse(dsn)
    if not parsed.password:
        return dsn
    user = parsed.username or ""
    host = parsed.hostname or ""
    port = f":{parsed.port}" if parsed.port else ""
    auth = f"{user}:***@" if user else "***@"
    return f"{parsed.scheme}://{auth}{host}{port}{parsed.path}"
