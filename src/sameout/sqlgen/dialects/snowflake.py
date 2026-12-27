"""Snowflake SQL generation."""

from sameout.sqlgen.dialects.base import Dialect


class SnowflakeDialect(Dialect):
    name = "snowflake"

    def varchar(self, expr: str) -> str:
        return f"TO_VARCHAR({expr})"

    def row_hash(self, expr: str) -> str:
        return f"HASH({expr})"

    def bit_xor_agg(self, expr: str) -> str:
        return f"BITXOR_AGG({expr})"

    def hex_uint(self, hex_expr: str, start: int, length: int = 15) -> str:
        return f"TO_NUMBER(SUBSTR({hex_expr}, {start}, {length}), 'XXXXXXXXXXXXXXX')"

    def chr(self, code: int) -> str:
        return f"CHAR({code})"

    def is_nan(self, expr: str) -> str:
        value = self.dbl(expr)
        return f"({value} != {value})"

    def is_pos_inf(self, expr: str) -> str:
        return f"({self.dbl(expr)} = CAST('inf' AS DOUBLE))"

    def is_neg_inf(self, expr: str) -> str:
        return f"({self.dbl(expr)} = CAST('-inf' AS DOUBLE))"
