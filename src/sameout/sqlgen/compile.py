"""Compile dialect-native 3-stage comparison SQL. Never selects raw user rows."""

from __future__ import annotations

from collections.abc import Sequence

from sqlglot import parse_one

from sameout.common.errors import UsageError
from sameout.common.keys import Key, key_columns
from sameout.sqlgen.dialects import Dialect, get_dialect, is_categorical_kind, is_numeric_kind
from sameout.sqlgen.profile import profile_sql
from sameout.sqlgen.safety import strip_sql
from sameout.sqlgen.template import render

QUANTILES = [i / 10 for i in range(11)] + [0.95, 0.99]
REPORT_QUANTILES = {"p50": "q5", "p95": "q11", "p99": "q12"}
# Bound the number of aggregate expressions per SELECT on wide models.
PROFILE_BATCH = 32
SEP_CODE = 30
HASH_SALT = "#sameout"


def wrap_query(sql: str, alias: str) -> str:
    """Wrap user SQL so nested WITH / ORDER BY / LIMIT stay inside a derived table."""
    body = strip_sql(sql)
    return f"{alias} AS (\n  SELECT * FROM (\n{body}\n  ) AS {alias}_src\n)"


def apply_query_scope(
    sql: str,
    *,
    dialect: str,
    where: str | None = None,
    sample: float | None = None,
    sample_by: Key | None = None,
) -> str:
    """Push optional filter and warehouse sampling guardrails around user SQL."""
    body = strip_sql(sql)
    if not where and sample is None:
        return body
    d = get_dialect(dialect)
    predicates = [f"({where}\n)"] if where else []
    if sample is not None and sample < 100:
        if not sample_by:
            raise UsageError("sampling requires --sample-by or --key with stable output columns")
        # A common hash threshold selects the same clusters across sides and stages.
        columns = [(name, "string") for name in key_columns(sample_by)]
        hashed = d.row_hash(encode_row(d, columns, 0))
        bucket = f"MOD(MOD({hashed}, 100000000) + 100000000, 100000000)"
        predicates.append(f"{bucket} < {sample * 1000000:.10f}")
    if not predicates:
        return body
    return f"SELECT * FROM (\n{body}\n) AS sameout_scoped WHERE " + " AND ".join(predicates)


def cte_prefix(old_sql: str, new_sql: str) -> str:
    return "WITH\n" + wrap_query(old_sql, "sameout_old") + ",\n" + wrap_query(new_sql, "sameout_new")


def encode_column(dialect: Dialect, name: str, kind: str, decimals: int) -> str:
    ident = dialect.q(name)
    varchar = dialect.varchar
    if kind == "float":
        rendered = varchar(dialect.round_float(ident, decimals))
        finite = dialect.concat("'F'", rendered)
        payload = (
            f"CASE WHEN {dialect.is_nan(ident)} THEN 'NaN' "
            f"WHEN {dialect.is_pos_inf(ident)} THEN '+Inf' "
            f"WHEN {dialect.is_neg_inf(ident)} THEN '-Inf' "
            f"ELSE {finite} END"
        )
    elif kind == "int":
        payload = dialect.concat("'I'", varchar(ident))
    elif kind == "bool":
        true_false = f"CASE WHEN {ident} THEN 'T' ELSE 'F' END"
        payload = dialect.concat("'B'", true_false)
    else:
        as_text = varchar(ident)
        payload = dialect.concat(
            "'S'",
            varchar(dialect.length(as_text)),
            "':'",
            as_text,
        )
    return f"CASE WHEN {ident} IS NULL THEN 'N' ELSE {payload} END"


def encode_row(dialect: Dialect, columns: Sequence[tuple[str, str]], decimals: int) -> str:
    if not columns:
        return "'__empty__'"
    parts = [encode_column(dialect, name, kind, decimals) for name, kind in columns]
    sep = dialect.chr(SEP_CODE)
    joined: list[str] = []
    for i, part in enumerate(parts):
        if i:
            joined.append(sep)
        joined.append(part)
    return dialect.concat(*joined)


def _hash_pair(dialect: Dialect, enc_expr: str) -> tuple[str, str]:
    h1 = dialect.row_hash(enc_expr)
    salted = dialect.concat(enc_expr, f"'{HASH_SALT}'")
    h2 = dialect.row_hash(salted)
    return h1, h2


def compile_stage1(
    old_sql: str,
    new_sql: str,
    columns: Sequence[tuple[str, str]],
    *,
    dialect: str,
    float_decimals: int,
    key: Key | None = None,
) -> str:
    d = get_dialect(dialect)
    enc = encode_row(d, columns, float_decimals)
    return _stage1_sql(old_sql, new_sql, d, enc, enc, key)


def _checksum_sql(d: Dialect, side: str) -> str:
    fields = [f"COUNT(*) AS {side}_n"]
    for part, aggregate in (("sum", d.sum_wide), ("xor", d.bit_xor_agg)):
        for i in (1, 2):
            value = d.varchar(f"COALESCE({aggregate(f'h{i}')}, 0)")
            fields.append(f"{value} AS {side}_{part}{i}")
    return f"SELECT {', '.join(fields)} FROM sameout_{side}_h"


def _stage1_sql(old_sql: str, new_sql: str, d: Dialect, old_enc: str, new_enc: str, key: Key | None) -> str:
    names = key_columns(key) if key else ()
    key_col = "".join(f"{d.q(name)} AS key_{i}, " for i, name in enumerate(names))
    grouping = "".join(f"key_{i}, " for i in range(len(names))) + "enc"
    metric = "keyed_mismatches" if key is not None else "row_mismatches"
    h1, h2 = _hash_pair(d, "enc")
    sql = render(
        "stage1",
        inputs=cte_prefix(old_sql, new_sql),
        key_col=key_col,
        old_enc=old_enc,
        new_enc=new_enc,
        h1=h1,
        h2=h2,
        grouping=grouping,
        metric=metric,
        old_checksum=_checksum_sql(d, "old"),
        new_checksum=_checksum_sql(d, "new"),
    )
    return _finalize(sql, d.name)


def compile_stage2(
    old_sql: str,
    new_sql: str,
    columns: Sequence[tuple[str, str]],
    *,
    dialect: str,
    key: Key | None,
    topk: int,
    include_totals: bool = False,
) -> str:
    d = get_dialect(dialect)
    parts: list[str] = []
    names = key_columns(key) if key else ()
    for side in ("old", "new"):
        for start in range(0, max(1, len(columns)), PROFILE_BATCH):
            parts.append(
                profile_sql(
                    d,
                    side,
                    columns[start : start + PROFILE_BATCH],
                    names,
                    QUANTILES,
                    include_totals=include_totals,
                    include_summary=start == 0,
                )
            )
        for name, kind in columns:
            if is_categorical_kind(kind):
                parts.append(d.categorical_profile_sql(side, name, topk))
    union = "\nUNION ALL\n".join(parts)
    sql = render("stage2", inputs=cte_prefix(old_sql, new_sql), metrics=union)
    return _finalize(sql, dialect)


def compile_stage3(
    old_sql: str,
    new_sql: str,
    columns: Sequence[tuple[str, str]],
    *,
    dialect: str,
    edges: dict[str, list[float]],
    topk_values: dict[str, list[str]],
    key: Key | None = None,
) -> str:
    d = get_dialect(dialect)
    parts: list[str] = []
    measures = []
    for name, kind in columns:
        if is_numeric_kind(kind):
            if not key or name not in key_columns(key):
                parts.append(d.wasserstein_sql(name, kind))
                measures.append((name, kind))
            if edges.get(name):
                parts.append(d.numeric_drift_sql(name, edges[name]))
        elif is_categorical_kind(kind):
            parts.append(d.categorical_counts_sql(name, topk_values.get(name, [])))
    if key and measures:
        for start in range(0, len(measures), PROFILE_BATCH):
            parts.append(d.paired_batch_sql(key, measures[start : start + PROFILE_BATCH]))
    if not parts:
        sql = f"{cte_prefix(old_sql, new_sql)}\nSELECT 'none' AS kind, '' AS column_name, '' AS metric, '0' AS value\n"
        return _finalize(sql, dialect)
    union = "\nUNION ALL\n".join(parts)
    sql = render("stage3", inputs=cte_prefix(old_sql, new_sql), metrics=union)
    return _finalize(sql, dialect)


def infer_output_columns(sql: str, dialect: str) -> list[str] | None:
    tree = parse_one(strip_sql(sql), read=dialect)
    names = list(getattr(tree, "named_selects", []))
    if not names or any(name == "*" or name.endswith(".*") for name in names):
        return None
    return names


def compile_stage1_rowhash(old_sql: str, new_sql: str, *, dialect: str, key: Key | None = None) -> str:
    d = get_dialect(dialect)
    old_enc = d.row_text("sameout_old")
    new_enc = d.row_text("sameout_new")
    return _stage1_sql(old_sql, new_sql, d, old_enc, new_enc, key)


def compile_emit_sql(
    old_sql: str,
    new_sql: str,
    columns: Sequence[tuple[str, str]] | None,
    *,
    dialect: str,
    float_decimals: int,
    key: Key | None,
    topk: int,
) -> str:
    inferred: list[tuple[str, str]] | None = None
    if columns is None:
        old_names = infer_output_columns(old_sql, dialect)
        new_names = infer_output_columns(new_sql, dialect)
        if old_names and new_names and old_names == new_names:
            inferred = [(name, "other") for name in old_names]
    cols = list(columns) if columns is not None else inferred
    if cols:
        stage1 = compile_stage1(old_sql, new_sql, cols, dialect=dialect, float_decimals=float_decimals, key=key)
        stage2_cols = cols
        note = "-- Column names inferred from the SELECT list; types treated as text for emit-sql.\n"
    else:
        stage1 = compile_stage1_rowhash(old_sql, new_sql, dialect=dialect, key=key)
        stage2_cols = []
        note = (
            "-- SELECT * (or unknown names): Stage 1 hashes dialect row text.\n"
            "-- Stage 2 emits table/key metrics only; column profiles need named outputs.\n"
        )
    stage2 = compile_stage2(
        old_sql,
        new_sql,
        stage2_cols,
        dialect=dialect,
        key=key,
        topk=topk,
    )
    return (
        f"-- sameout emit-sql dialect={dialect}\n"
        f"{note}"
        "-- Stage 1: exact row counts + order-independent multiset checksum\n"
        f"{stage1};\n\n"
        "-- Stage 2: fan-out (when --key is set) and column profile / baseline quantiles\n"
        f"{stage2};\n\n"
        "-- Stage 3: in-SQL PSI and binned KS using Stage 2 baseline quantile edges.\n"
        "-- `sameout query` computes Stage 3 after reading those edges; emit-sql prints Stages 1-2.\n"
    )


def parse_check_sql(sql: str, dialect: str) -> None:
    parse_one(sql, read=dialect)


def _finalize(sql: str, dialect: str) -> str:
    # Validate that sqlglot can parse the compiled statement for this dialect.
    parse_one(sql, read=dialect)
    return sql.strip() + "\n"
