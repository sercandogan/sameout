"""Error types mapped to CLI exit codes."""

from __future__ import annotations


class SameoutError(Exception):
    """Base error."""

    exit_code = 2


class UsageError(SameoutError):
    """Invalid CLI input, missing files, or unreadable SQL."""

    exit_code = 2


class UnverifiedError(SameoutError):
    """The check could not be completed safely or deterministically."""

    exit_code = 3
