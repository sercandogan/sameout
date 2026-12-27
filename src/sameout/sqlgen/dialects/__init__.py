"""Public dialect registry and shared output type classification."""

from sameout.common.errors import UsageError
from sameout.sqlgen.dialects.base import Dialect, quote_ident
from sameout.sqlgen.dialects.bigquery import BigQueryDialect
from sameout.sqlgen.dialects.duckdb import DuckDBDialect
from sameout.sqlgen.dialects.postgres import PostgresDialect
from sameout.sqlgen.dialects.snowflake import SnowflakeDialect

__all__ = [
    "SUPPORTED_DIALECTS",
    "Dialect",
    "classify_type",
    "get_dialect",
    "is_categorical_kind",
    "is_numeric_kind",
    "normalize_dialect",
    "quote_ident",
]

_DIALECTS: dict[str, type[Dialect]] = {
    cls.name: cls for cls in (DuckDBDialect, PostgresDialect, SnowflakeDialect, BigQueryDialect)
}
SUPPORTED_DIALECTS = tuple(_DIALECTS)
_ALIASES = {"postgresql": "postgres", "pg": "postgres", "bq": "bigquery", "google": "bigquery"}


def normalize_dialect(name: str) -> str:
    dialect = name.strip().lower()
    dialect = _ALIASES.get(dialect, dialect)
    if dialect not in _DIALECTS:
        raise UsageError(f"unsupported dialect {name!r}; expected one of {', '.join(SUPPORTED_DIALECTS)}")
    return dialect


def get_dialect(name: str) -> Dialect:
    return _DIALECTS[normalize_dialect(name)]()


def classify_type(type_name: str) -> str:
    t = type_name.lower()
    if "bool" in t:
        return "bool"
    if any(tok in t for tok in ("double", "float", "real", "decimal", "numeric", "bignumeric")):
        return "float"
    if t in {"number", "numeric"} or t.startswith("number(") or t.startswith("decimal"):
        return "float"
    if any(tok in t for tok in ("int", "serial", "byteint", "hugeint")):
        return "int"
    if any(tok in t for tok in ("char", "text", "string", "varchar", "uuid", "json", "enum")):
        return "string"
    if any(tok in t for tok in ("timestamp", "datetime", "date", "time")):
        return "temporal"
    if any(tok in t for tok in ("variant", "object", "array")):
        return "other"
    return "other"


def is_numeric_kind(kind: str) -> bool:
    return kind in {"int", "float"}


def is_categorical_kind(kind: str) -> bool:
    return kind in {"string", "bool", "other", "temporal"}
