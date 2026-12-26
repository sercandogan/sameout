"""Dialect-native SQL fragments for DuckDB, Postgres, Snowflake, and BigQuery."""

from __future__ import annotations

from sqlglot import exp

from sameout.common.errors import UsageError
from sameout.common.model import FrozenModel

SUPPORTED_DIALECTS = ("duckdb", "postgres", "snowflake", "bigquery")


def normalize_dialect(name: str) -> str:
    dialect = name.strip().lower()
    if dialect in {"postgresql", "pg"}:
        dialect = "postgres"
    if dialect in {"bq", "google"}:
        dialect = "bigquery"
    if dialect not in SUPPORTED_DIALECTS:
        raise UsageError(
            f"unsupported dialect {name!r}; expected one of {', '.join(SUPPORTED_DIALECTS)}"
        )
    return dialect


def quote_ident(name: str, dialect: str) -> str:
    return exp.to_identifier(name, quoted=True).sql(dialect=dialect)


class Dialect(FrozenModel):
    name: str

    def q(self, name: str) -> str:
        return quote_ident(name, self.name)

    def varchar(self, expr: str) -> str:
        if self.name == "duckdb":
            return f"CAST({expr} AS VARCHAR)"
        if self.name == "postgres":
            return f"CAST({expr} AS TEXT)"
        if self.name == "snowflake":
            return f"TO_VARCHAR({expr})"
        return f"CAST({expr} AS STRING)"

    def dbl(self, expr: str) -> str:
        if self.name == "bigquery":
            return f"CAST({expr} AS FLOAT64)"
        if self.name == "snowflake":
            return f"CAST({expr} AS DOUBLE)"
        if self.name == "duckdb":
            return f"CAST({expr} AS DOUBLE)"
        return f"CAST({expr} AS DOUBLE PRECISION)"

    def md5_hex(self, expr: str) -> str:
        if self.name == "bigquery":
            return f"TO_HEX(MD5({expr}))"
        return f"MD5({expr})"

    def row_hash(self, expr: str) -> str:
        """Dialect-native 64-bit hash of a normalized row encoding."""
        if self.name == "duckdb":
            return f"CAST(HASH({expr}) AS HUGEINT)"
        if self.name == "postgres":
            return f"(('x' || SUBSTR(MD5({expr}), 1, 16))::bit(64)::bigint)"
        if self.name == "snowflake":
            return f"HASH({expr})"
        return f"FARM_FINGERPRINT({expr})"

    def bit_xor_agg(self, expr: str) -> str:
        if self.name == "snowflake":
            return f"BITXOR_AGG({expr})"
        return f"BIT_XOR({expr})"

    def hex_uint(self, hex_expr: str, start: int, length: int = 15) -> str:
        piece = f"SUBSTR({hex_expr}, {start}, {length})"
        if self.name == "duckdb":
            return f"CAST(('0x' || {piece}) AS HUGEINT)"
        if self.name == "postgres":
            return f"(('x' || {piece})::bit(60)::bigint)::numeric"
        if self.name == "snowflake":
            return f"TO_NUMBER({piece}, 'XXXXXXXXXXXXXXX')"
        return f"CAST(CONCAT('0x', {piece}) AS INT64)"

    def sum_wide(self, expr: str) -> str:
        if self.name == "bigquery":
            return f"SUM(CAST({expr} AS BIGNUMERIC))"
        if self.name == "postgres":
            return f"SUM(CAST({expr} AS NUMERIC))"
        if self.name == "duckdb":
            return f"SUM(CAST({expr} AS HUGEINT))"
        return f"SUM({expr})"

    def chr(self, code: int) -> str:
        if self.name == "snowflake":
            return f"CHAR({code})"
        if self.name == "bigquery":
            return f"CODE_POINTS_TO_STRING([{code}])"
        return f"CHR({code})"

    def concat(self, *parts: str) -> str:
        if not parts:
            return "''"
        if len(parts) == 1:
            return parts[0]
        if self.name == "postgres":
            return "(" + " || ".join(parts) + ")"
        return "CONCAT(" + ", ".join(parts) + ")"

    def is_nan(self, expr: str) -> str:
        value = self.dbl(expr)
        if self.name == "duckdb":
            return f"ISNAN({value})"
        if self.name == "bigquery":
            return f"IS_NAN({value})"
        if self.name == "postgres":
            return f"({value} = 'NaN'::double precision)"
        return f"({value} != {value})"

    def is_pos_inf(self, expr: str) -> str:
        value = self.dbl(expr)
        if self.name == "duckdb":
            return f"(ISINF({value}) AND {value} > 0)"
        if self.name == "bigquery":
            return f"(IS_INF({value}) AND {value} > 0)"
        if self.name == "postgres":
            return f"({value} = 'Infinity'::double precision)"
        return f"({value} = CAST('inf' AS DOUBLE))"

    def is_neg_inf(self, expr: str) -> str:
        value = self.dbl(expr)
        if self.name == "duckdb":
            return f"(ISINF({value}) AND {value} < 0)"
        if self.name == "bigquery":
            return f"(IS_INF({value}) AND {value} < 0)"
        if self.name == "postgres":
            return f"({value} = '-Infinity'::double precision)"
        return f"({value} = CAST('-inf' AS DOUBLE))"

    def round_float(self, expr: str, decimals: int) -> str:
        # Keep fixed-point columns exact. PostgreSQL's two-argument ROUND requires NUMERIC.
        value = f"CAST({expr} AS NUMERIC)" if self.name == "postgres" else expr
        rounded = f"ROUND({value}, {decimals})"
        if self.name == "bigquery":
            return f"CAST({rounded} AS BIGNUMERIC)"
        return f"CAST({rounded} AS DECIMAL(38, {decimals}))"

    def stddev(self, expr: str) -> str:
        return f"STDDEV_SAMP({expr})"

    def ln(self, expr: str) -> str:
        return f"LN({expr})"

    def greatest(self, a: str, b: str) -> str:
        return f"GREATEST({a}, {b})"

    def quantile_expr(self, expr: str, quantile: float, index: int) -> str:
        lit = _fmt_q(quantile)
        if self.name == "duckdb":
            return f"QUANTILE_CONT({expr}, {lit})"
        if self.name in {"postgres", "snowflake"}:
            return f"PERCENTILE_CONT({lit}) WITHIN GROUP (ORDER BY {expr})"
        return f"APPROX_QUANTILES({expr}, 10)[OFFSET({index})]"

    def quantile_select_list(self, expr: str, quantiles: list[float]) -> list[str]:
        cols: list[str] = []
        for i, q in enumerate(quantiles):
            cols.append(f"{self.quantile_expr(expr, q, i)} AS q{i}")
        return cols

    def length(self, expr: str) -> str:
        return f"LENGTH({expr})"

    def finite_numeric(self, expr: str) -> str:
        """True when a numeric value is non-null and neither NaN nor infinite."""
        return (
            f"({expr} IS NOT NULL AND NOT {self.is_nan(expr)} "
            f"AND NOT {self.is_pos_inf(expr)} AND NOT {self.is_neg_inf(expr)})"
        )

    def table_sample(self, percent: float) -> str:
        pct = _fmt_q(percent)
        if self.name == "duckdb":
            return f"USING SAMPLE {pct}%"
        if self.name == "postgres":
            return f"TABLESAMPLE BERNOULLI ({pct})"
        if self.name == "snowflake":
            return f"TABLESAMPLE BERNOULLI ({pct})"
        return f"TABLESAMPLE SYSTEM ({pct} PERCENT)"


def _fmt_q(q: float) -> str:
    text = f"{q:.10f}".rstrip("0").rstrip(".")
    return text if text else "0"


def get_dialect(name: str) -> Dialect:
    return Dialect(name=normalize_dialect(name))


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
