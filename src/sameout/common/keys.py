"""One column name or an ordered group of key columns."""

from typing import Annotated

from pydantic import AfterValidator


def key_columns(key: str | tuple[str, ...]) -> tuple[str, ...]:
    return (key,) if isinstance(key, str) else key


def _validate_key(key: str | tuple[str, ...]) -> str | tuple[str, ...]:
    columns = key_columns(key)
    if not columns or any(not name.strip() for name in columns):
        raise ValueError("key must contain nonempty column names")
    if len(set(columns)) != len(columns):
        raise ValueError("key columns must be distinct")
    return columns[0] if len(columns) == 1 else columns


Key = Annotated[str | tuple[str, ...], AfterValidator(_validate_key)]
