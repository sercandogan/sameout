"""BigQuery SQL generation."""

from sameout.sqlgen.dialects.base import Dialect


class BigQueryDialect(Dialect):
    name = "bigquery"
    text_type = "STRING"
    double_type = "FLOAT64"
    wide_integer_type = "BIGNUMERIC"

    def row_text(self, alias: str) -> str:
        return f"TO_JSON_STRING({alias})"

    def md5_hex(self, expr: str) -> str:
        return f"TO_HEX(MD5({expr}))"

    def row_hash(self, expr: str) -> str:
        return f"FARM_FINGERPRINT({expr})"

    def hex_uint(self, hex_expr: str, start: int, length: int = 15) -> str:
        return f"CAST(CONCAT('0x', SUBSTR({hex_expr}, {start}, {length})) AS INT64)"

    def sum_wide(self, expr: str) -> str:
        return f"SUM(CAST({expr} AS BIGNUMERIC))"

    def chr(self, code: int) -> str:
        return f"CODE_POINTS_TO_STRING([{code}])"

    def is_nan(self, expr: str) -> str:
        return f"IS_NAN({self.dbl(expr)})"

    def is_pos_inf(self, expr: str) -> str:
        value = self.dbl(expr)
        return f"(IS_INF({value}) AND {value} > 0)"

    def is_neg_inf(self, expr: str) -> str:
        value = self.dbl(expr)
        return f"(IS_INF({value}) AND {value} < 0)"

    def round_float(self, expr: str, decimals: int) -> str:
        return f"CAST(ROUND({expr}, {decimals}) AS BIGNUMERIC)"

    def quantile_expr(self, expr: str, quantile: float, index: int) -> str:
        return f"APPROX_QUANTILES({expr}, 100)[OFFSET({round(quantile * 100)})]"
