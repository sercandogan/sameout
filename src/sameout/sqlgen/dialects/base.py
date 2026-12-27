"""SQL rendering contract. Dialects never open warehouse connections."""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from typing import ClassVar

from sqlglot import exp

from sameout.common.keys import Key
from sameout.sqlgen import drift, impact


def quote_ident(name: str, dialect: str) -> str:
    return exp.to_identifier(name, quoted=True).sql(dialect=dialect)


def quantile_literal(q: float) -> str:
    return f"{q:.10f}".rstrip("0").rstrip(".") or "0"


class Dialect(ABC):
    name: ClassVar[str]
    text_type = "VARCHAR"
    double_type = "DOUBLE"
    wide_integer_type = "DECIMAL(38,0)"

    def q(self, name: str) -> str:
        return quote_ident(name, self.name)

    def literal(self, value: str) -> str:
        return exp.Literal.string(value).sql(dialect=self.name)

    def varchar(self, expr: str) -> str:
        return f"CAST({expr} AS {self.text_type})"

    def row_text(self, alias: str) -> str:
        return self.varchar(alias)

    def dbl(self, expr: str) -> str:
        return f"CAST({expr} AS {self.double_type})"

    def md5_hex(self, expr: str) -> str:
        return f"MD5({expr})"

    @abstractmethod
    def row_hash(self, expr: str) -> str:
        """Return a 64-bit hash that supports the native XOR aggregate."""

    def bit_xor_agg(self, expr: str) -> str:
        return f"BIT_XOR({expr})"

    @abstractmethod
    def hex_uint(self, hex_expr: str, start: int, length: int = 15) -> str: ...

    def sum_wide(self, expr: str) -> str:
        return f"SUM({expr})"

    def chr(self, code: int) -> str:
        return f"CHR({code})"

    def concat(self, *parts: str) -> str:
        if len(parts) < 2:
            return parts[0] if parts else "''"
        return "CONCAT(" + ", ".join(parts) + ")"

    @abstractmethod
    def is_nan(self, expr: str) -> str: ...

    @abstractmethod
    def is_pos_inf(self, expr: str) -> str: ...

    @abstractmethod
    def is_neg_inf(self, expr: str) -> str: ...

    def finite_numeric(self, expr: str) -> str:
        return (
            f"({expr} IS NOT NULL AND NOT {self.is_nan(expr)} "
            f"AND NOT {self.is_pos_inf(expr)} AND NOT {self.is_neg_inf(expr)})"
        )

    def round_float(self, expr: str, decimals: int) -> str:
        return f"CAST(ROUND({expr}, {decimals}) AS DECIMAL(38, {decimals}))"

    def stddev(self, expr: str) -> str:
        return f"STDDEV_SAMP({expr})"

    def ln(self, expr: str) -> str:
        return f"LN({expr})"

    def greatest(self, a: str, b: str) -> str:
        return f"GREATEST({a}, {b})"

    def quantile_expr(self, expr: str, quantile: float, index: int) -> str:
        return f"PERCENTILE_CONT({quantile_literal(quantile)}) WITHIN GROUP (ORDER BY {expr})"

    def quantile_select_list(self, expr: str, quantiles: list[float]) -> list[str]:
        return [f"{self.quantile_expr(expr, q, i)} AS q{i}" for i, q in enumerate(quantiles)]

    def length(self, expr: str) -> str:
        return f"LENGTH({expr})"

    def difference_operand(self, expr: str, kind: str) -> str:
        # Widen integers before subtraction, preserving unit changes above 2**53.
        return f"CAST({expr} AS {self.wide_integer_type})" if kind == "int" else expr

    def wasserstein_sql(self, name: str, kind: str) -> str:
        return impact.wasserstein_sql(self, name, kind)

    def paired_sql(self, key: Key, name: str, kind: str) -> str:
        return impact.paired_sql(self, key, name, kind)

    def numeric_drift_sql(self, name: str, edges: Sequence[float]) -> str:
        """Build the complete PSI, KS and finite-count query for one column."""
        return drift.numeric_drift_sql(self, name, edges)

    def psi_sql(self, name: str, edges: Sequence[float]) -> str:
        """Return one PSI metric row. The shared sameout_bins CTE is in scope."""
        return drift.psi_sql(self, name)

    def ks_sql(self, name: str, edges: Sequence[float]) -> str:
        """Return one KS metric row. The shared sameout_bins CTE is in scope."""
        return drift.ks_sql(self, name)

    def categorical_profile_sql(self, side: str, name: str, topk: int) -> str:
        return drift.categorical_profile_sql(self, side, name, topk)

    def categorical_counts_sql(self, name: str, topk_values: Sequence[str]) -> str:
        return drift.categorical_counts_sql(self, name, topk_values)
