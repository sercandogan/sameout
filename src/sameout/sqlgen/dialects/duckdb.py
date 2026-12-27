"""DuckDB SQL generation."""

from sameout.sqlgen.dialects.base import Dialect, quantile_literal


class DuckDBDialect(Dialect):
    name = "duckdb"
    lateral_values = True

    def temporary_reference(self, name: str) -> str:
        return f"temp.main.{name}"

    def row_hash(self, expr: str) -> str:
        return f"CAST(HASH({expr}) AS HUGEINT)"

    def hex_uint(self, hex_expr: str, start: int, length: int = 15) -> str:
        return f"CAST(('0x' || SUBSTR({hex_expr}, {start}, {length})) AS HUGEINT)"

    def sum_wide(self, expr: str) -> str:
        return f"SUM(CAST({expr} AS HUGEINT))"

    def is_nan(self, expr: str) -> str:
        return f"ISNAN({self.dbl(expr)})"

    def is_pos_inf(self, expr: str) -> str:
        value = self.dbl(expr)
        return f"(ISINF({value}) AND {value} > 0)"

    def is_neg_inf(self, expr: str) -> str:
        value = self.dbl(expr)
        return f"(ISINF({value}) AND {value} < 0)"

    def quantile_expr(self, expr: str, quantile: float, index: int) -> str:
        # DECIMAL inputs retain their original scale and truncate interpolated fractions.
        return f"QUANTILE_CONT({self.dbl(expr)}, {quantile_literal(quantile)})"
