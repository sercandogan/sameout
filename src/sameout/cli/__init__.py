"""sameout command-line interface."""

from __future__ import annotations

from sameout.cli.main import main
from sameout.cli.output import emit_with_schema

__all__ = ["emit_with_schema", "main"]
