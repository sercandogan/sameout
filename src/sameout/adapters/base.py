"""Adapter protocol: warehouse drivers plug in without rewriting the engine."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class Adapter(Protocol):
    dialect: str

    def execute(self, sql: str) -> list[dict[str, Any]]:
        """Run a check query that returns compact metrics, never user result rows."""

    def describe(self, sql: str) -> list[tuple[str, str]]:
        """Return output column names and types for a SELECT, without fetching rows."""

    def close(self) -> None:
        """Release the connection."""
