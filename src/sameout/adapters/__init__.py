"""Open a built-in adapter from a --db path or DSN."""

from __future__ import annotations

from sameout.adapters.base import Adapter
from sameout.adapters.duckdb import DuckDBAdapter
from sameout.adapters.snowflake import SnowflakeSettings, resolve_snowflake_settings
from sameout.common.errors import UsageError


def open_adapter(
    db: str | None = None,
    *,
    timeout_s: float = 30.0,
    adapter: str | None = None,
    dsn: str | None = None,
    snowflake: SnowflakeSettings | None = None,
    snowflake_profile: SnowflakeSettings | None = None,
) -> Adapter:
    chosen = (adapter or "").strip().lower() or None
    target = (dsn or db or "").strip()
    lowered = target.lower()
    if chosen in {"postgres", "postgresql", "pg"} or (
        chosen is None and (lowered.startswith("postgres://") or lowered.startswith("postgresql://"))
    ):
        from sameout.adapters.postgres import PostgresAdapter

        if not target:
            raise UsageError("Postgres requires --db or --dsn")
        return PostgresAdapter(target, timeout_s=timeout_s)
    if chosen == "snowflake" or (chosen is None and lowered.startswith("snowflake://")):
        from sameout.adapters.snowflake import SnowflakeAdapter

        if target and not lowered.startswith("snowflake://"):
            raise UsageError(
                "Snowflake --db/--dsn must be a snowflake:// URL; omit --db to use "
                "SNOWFLAKE_* environment variables or [snowflake] in sameout.toml"
            )
        dsn_value = target if lowered.startswith("snowflake://") else None
        settings = resolve_snowflake_settings(
            dsn=dsn_value, toml=snowflake, profile=snowflake_profile
        )
        return SnowflakeAdapter(dsn_value, timeout_s=timeout_s, settings=settings)
    if chosen not in {None, "duckdb"}:
        raise UsageError(f"unsupported adapter {adapter!r}; expected duckdb, postgres, or snowflake")
    if not target:
        raise UsageError("--db or --dsn is required")
    return DuckDBAdapter(target, timeout_s=timeout_s)


__all__ = ["Adapter", "DuckDBAdapter", "open_adapter"]
