"""PostgreSQL SQL generation."""

from sameout.sqlgen.dialects.base import Dialect


class PostgresDialect(Dialect):
    name = "postgres"
    lateral_values = True
    text_type = "TEXT"
    double_type = "DOUBLE PRECISION"

    def row_hash(self, expr: str) -> str:
        return f"(('x' || SUBSTR(MD5({expr}), 1, 16))::bit(64)::bigint)"

    def hex_uint(self, hex_expr: str, start: int, length: int = 15) -> str:
        return f"(('x' || SUBSTR({hex_expr}, {start}, {length}))::bit(60)::bigint)::numeric"

    def sum_wide(self, expr: str) -> str:
        return f"SUM(CAST({expr} AS NUMERIC))"

    def concat(self, *parts: str) -> str:
        if len(parts) < 2:
            return super().concat(*parts)
        return "(" + " || ".join(parts) + ")"

    def is_nan(self, expr: str) -> str:
        return f"({self.dbl(expr)} = 'NaN'::double precision)"

    def is_pos_inf(self, expr: str) -> str:
        return f"({self.dbl(expr)} = 'Infinity'::double precision)"

    def is_neg_inf(self, expr: str) -> str:
        return f"({self.dbl(expr)} = '-Infinity'::double precision)"

    def round_float(self, expr: str, decimals: int) -> str:
        # The two-argument ROUND requires NUMERIC.
        return super().round_float(f"CAST({expr} AS NUMERIC)", decimals)
