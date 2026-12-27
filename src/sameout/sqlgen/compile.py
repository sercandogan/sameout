"""Compile dialect-native 3-stage comparison SQL. Never selects raw user rows."""

from __future__ import annotations

from collections.abc import Sequence

from sqlglot import exp, parse_one

from sameout.common.errors import UsageError
from sameout.common.keys import Key, key_columns
from sameout.sqlgen.dialects import Dialect, get_dialect, is_categorical_kind, is_numeric_kind
from sameout.sqlgen.safety import strip_sql

QUANTILES = [i / 10 for i in range(11)]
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


def _stage1_sql(
    old_sql: str, new_sql: str, d: Dialect, old_enc: str, new_enc: str, key: Key | None
) -> str:
    names = key_columns(key) if key else ()
    key_col = "".join(f"{d.q(name)} AS key_{i}, " for i, name in enumerate(names))
    grouping = "".join(f"key_{i}, " for i in range(len(names))) + "enc"
    metric = "keyed_mismatches" if key is not None else "row_mismatches"
    h1, h2 = _hash_pair(d, "enc")
    sql = f"""{cte_prefix(old_sql, new_sql)},
sameout_old_enc AS (
  SELECT {key_col}{old_enc} AS enc FROM sameout_old
),
sameout_new_enc AS (
  SELECT {key_col}{new_enc} AS enc FROM sameout_new
),
sameout_old_h AS (
  SELECT {h1} AS h1, {h2} AS h2 FROM sameout_old_enc
),
sameout_new_h AS (
  SELECT {h1} AS h1, {h2} AS h2 FROM sameout_new_enc
),
sameout_differences AS (
  SELECT SUM(delta) AS excess FROM (
    SELECT {grouping}, 1 AS delta FROM sameout_old_enc
    UNION ALL
    SELECT {grouping}, -1 AS delta FROM sameout_new_enc
  ) combined
  GROUP BY {grouping}
  HAVING SUM(delta) <> 0
)
SELECT
  COUNT(*) AS {metric},
  COALESCE(SUM(CASE WHEN excess > 0 THEN excess ELSE 0 END), 0) AS old_only,
  COALESCE(SUM(CASE WHEN excess < 0 THEN -excess ELSE 0 END), 0) AS new_only,
  (SELECT COUNT(*) FROM sameout_old) AS old_n,
  (SELECT COUNT(*) FROM sameout_new) AS new_n,
  {d.varchar(f"(SELECT COALESCE({d.sum_wide('h1')}, 0) FROM sameout_old_h)")} AS old_sum1,
  {d.varchar(f"(SELECT COALESCE({d.sum_wide('h2')}, 0) FROM sameout_old_h)")} AS old_sum2,
  {d.varchar(f"(SELECT COALESCE({d.bit_xor_agg('h1')}, 0) FROM sameout_old_h)")} AS old_xor1,
  {d.varchar(f"(SELECT COALESCE({d.bit_xor_agg('h2')}, 0) FROM sameout_old_h)")} AS old_xor2,
  {d.varchar(f"(SELECT COALESCE({d.sum_wide('h1')}, 0) FROM sameout_new_h)")} AS new_sum1,
  {d.varchar(f"(SELECT COALESCE({d.sum_wide('h2')}, 0) FROM sameout_new_h)")} AS new_sum2,
  {d.varchar(f"(SELECT COALESCE({d.bit_xor_agg('h1')}, 0) FROM sameout_new_h)")} AS new_xor1,
  {d.varchar(f"(SELECT COALESCE({d.bit_xor_agg('h2')}, 0) FROM sameout_new_h)")} AS new_xor2
FROM sameout_differences
"""
    return _finalize(sql, d.name)


def _metric_row(side: str, kind: str, column: str, metric: str, value_sql: str, dialect: Dialect) -> str:
    col_lit = _sql_str(column, dialect)
    return (
        "SELECT "
        f"{_sql_str(side, dialect)} AS side, "
        f"{_sql_str(kind, dialect)} AS kind, "
        f"{col_lit} AS column_name, "
        f"{_sql_str(metric, dialect)} AS metric, "
        f"{dialect.varchar(value_sql)} AS value"
    )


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
    for side, table in (("old", "sameout_old"), ("new", "sameout_new")):
        parts.append(
            _metric_row(side, "table", "", "n", f"(SELECT COUNT(*) FROM {table})", d)
        )
        if names:
            label = ", ".join(names)
            identifiers = ", ".join(d.q(name) for name in names)
            groups = f"(SELECT COUNT(*) AS cnt FROM {table} GROUP BY {identifiers}) g"
            for metric, expression in (
                ("n_groups", f"SELECT COUNT(*) FROM {groups}"),
                ("n_dup_keys", f"SELECT COUNT(*) FROM {groups} WHERE cnt > 1"),
                ("max_rows_per_key", f"SELECT COALESCE(MAX(cnt), 0) FROM {groups}"),
            ):
                parts.append(_metric_row(side, "key", label, metric, f"({expression})", d))
        n_sql = f"(SELECT COUNT(*) FROM {table})"
        for name, kind in columns:
            ident = d.q(name)
            parts.append(
                _metric_row(
                    side,
                    "column",
                    name,
                    "nulls",
                    f"(SELECT COUNT(*) FROM {table} WHERE {ident} IS NULL)",
                    d,
                )
            )
            parts.append(
                _metric_row(
                    side,
                    "column",
                    name,
                    "n_distinct",
                    f"(SELECT COUNT(DISTINCT {ident}) FROM {table})",
                    d,
                )
            )
            parts.append(
                _metric_row(
                    side,
                    "column",
                    name,
                    "null_rate",
                    (
                        f"(SELECT CASE WHEN {n_sql} = 0 THEN 0 ELSE "
                        f"{d.dbl(f'(SELECT COUNT(*) FROM {table} WHERE {ident} IS NULL)')} "
                        f"/ {d.dbl(n_sql)} END)"
                    ),
                    d,
                )
            )
            if kind == "float":
                nonfinite_n = (
                    f"(SELECT COUNT(*) FROM {table} WHERE {ident} IS NOT NULL "
                    f"AND NOT {d.finite_numeric(ident)})"
                )
                parts.append(
                    _metric_row(
                        side,
                        "column",
                        name,
                        "nonfinite_rate",
                        (
                            f"(SELECT CASE WHEN {n_sql} = 0 THEN 0 ELSE "
                            f"{d.dbl(nonfinite_n)} / {d.dbl(n_sql)} END)"
                        ),
                        d,
                    )
                )
            if is_numeric_kind(kind):
                finite = d.finite_numeric(ident) if kind == "float" else f"{ident} IS NOT NULL"
                if include_totals and name not in names:
                    total = f"(SELECT SUM({ident}) FROM {table} WHERE {finite})"
                    parts.append(_metric_row(side, "column", name, "total", total, d))
                parts.append(
                    _metric_row(
                        side,
                        "column",
                        name,
                        "min",
                        f"(SELECT MIN({ident}) FROM {table} WHERE {finite})",
                        d,
                    )
                )
                parts.append(
                    _metric_row(
                        side,
                        "column",
                        name,
                        "max",
                        f"(SELECT MAX({ident}) FROM {table} WHERE {finite})",
                        d,
                    )
                )
                parts.append(
                    _metric_row(
                        side,
                        "column",
                        name,
                        "mean",
                        f"(SELECT AVG({d.dbl(ident)}) FROM {table} WHERE {finite})",
                        d,
                    )
                )
                parts.append(
                    _metric_row(
                        side,
                        "column",
                        name,
                        "std",
                        f"(SELECT {d.stddev(d.dbl(ident))} FROM {table} WHERE {finite})",
                        d,
                    )
                )
                qcols = d.quantile_select_list(ident, QUANTILES)
                qselect = ", ".join(qcols)
                for i, _q in enumerate(QUANTILES):
                    parts.append(
                        _metric_row(
                            side,
                            "quantile",
                            name,
                            f"q{i}",
                            (
                                f"(SELECT q{i} FROM (SELECT {qselect} FROM {table} "
                                f"WHERE {finite}) qq)"
                            ),
                            d,
                        )
                    )
            if is_categorical_kind(kind):
                cat_expr = d.varchar(ident)
                parts.append(
                    "SELECT "
                    f"{_sql_str(side, d)} AS side, "
                    f"{_sql_str('topk', d)} AS kind, "
                    f"{_sql_str(name, d)} AS column_name, "
                    f"{d.varchar('bucket')} AS metric, "
                    f"{d.varchar('cnt')} AS value "
                    "FROM ("
                    f"SELECT COALESCE({cat_expr}, '__NULL__') AS bucket, COUNT(*) AS cnt "
                    f"FROM {table} "
                    f"GROUP BY {ident} "
                    f"ORDER BY COUNT(*) DESC, COALESCE({cat_expr}, '__NULL__') ASC "
                    f"LIMIT {max(1, int(topk))}"
                    ") topk_src"
                )
    union = "\nUNION ALL\n".join(parts)
    sql = (
        f"{cte_prefix(old_sql, new_sql)}\n"
        f"SELECT side, kind, column_name, metric, value FROM (\n{union}\n) metrics\n"
        "ORDER BY side, kind, column_name, metric, value\n"
    )
    return _finalize(sql, dialect)


def _bin_case(dialect: Dialect, ident: str, edges: Sequence[float]) -> str:
    collapsed = _collapse(edges)
    if not collapsed:
        return f"CASE WHEN {ident} IS NULL THEN NULL ELSE 0 END"
    if len(collapsed) == 1:
        # Constant baseline: bin 0 is the constant, bin 1 is any other finite value.
        lit = _num(collapsed[0])
        return (
            f"CASE WHEN {ident} IS NULL THEN NULL "
            f"WHEN {dialect.dbl(ident)} = {lit} THEN 0 ELSE 1 END"
        )
    clauses = [f"WHEN {ident} IS NULL THEN NULL"]
    for i in range(1, len(collapsed)):
        lit = _num(collapsed[i])
        clauses.append(f"WHEN {dialect.dbl(ident)} <= {lit} THEN {i - 1}")
    last = len(collapsed) - 2
    return "CASE " + " ".join(clauses) + f" ELSE {last} END"


def _n_bins(edges: Sequence[float]) -> int:
    collapsed = _collapse(edges)
    if len(collapsed) <= 1:
        return 2 if collapsed else 1
    return len(collapsed) - 1


def compile_stage3(
    old_sql: str,
    new_sql: str,
    columns: Sequence[tuple[str, str]],
    *,
    dialect: str,
    edges: dict[str, list[float]],
    topk_values: dict[str, list[str]],
) -> str:
    d = get_dialect(dialect)
    parts: list[str] = []
    for name, kind in columns:
        ident = d.q(name)
        if is_numeric_kind(kind) and name in edges and len(_collapse(edges[name])) >= 1:
            bin_expr = _bin_case(d, ident, edges[name])
            n_bins = _n_bins(edges[name])
            # PSI and binned KS computed in SQL from baseline quantile bins.
            parts.append(_numeric_drift_sql(d, name, ident, bin_expr, n_bins))
        if is_categorical_kind(kind):
            values = topk_values.get(name, [])
            parts.append(_categorical_counts_sql(d, name, ident, values))
    if not parts:
        sql = (
            f"{cte_prefix(old_sql, new_sql)}\n"
            "SELECT 'none' AS kind, '' AS column_name, '' AS metric, '0' AS value\n"
        )
        return _finalize(sql, dialect)
    union = "\nUNION ALL\n".join(parts)
    sql = (
        f"{cte_prefix(old_sql, new_sql)}\n"
        f"SELECT kind, column_name, metric, value FROM (\n{union}\n) drift\n"
        "ORDER BY kind, column_name, metric, value\n"
    )
    return _finalize(sql, dialect)


def _numeric_drift_sql(
    dialect: Dialect,
    name: str,
    ident: str,
    bin_expr: str,
    n_bins: int,
) -> str:
    # Build per-bin counts then PSI and KS D in SQL.
    spine = " UNION ALL ".join(f"SELECT {i} AS bin" for i in range(n_bins))
    eps = "0.000001"
    old_pct = dialect.greatest(
        f"({dialect.dbl('n_old')} / {dialect.dbl('NULLIF(tot_old, 0)')})",
        eps,
    )
    new_pct = dialect.greatest(
        f"({dialect.dbl('n_new')} / {dialect.dbl('NULLIF(tot_new, 0)')})",
        eps,
    )
    psi_term = f"(({new_pct}) - ({old_pct})) * {dialect.ln(f'(({new_pct}) / ({old_pct}))')}"
    cdf_old = (
        "SUM(n_old) OVER (ORDER BY bin ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) "
        f"/ {dialect.dbl('NULLIF(tot_old, 0)')}"
    )
    cdf_new = (
        "SUM(n_new) OVER (ORDER BY bin ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) "
        f"/ {dialect.dbl('NULLIF(tot_new, 0)')}"
    )
    inner = f"""
SELECT
  {_sql_str(name, dialect)} AS column_name,
  {dialect.varchar('psi_val')} AS psi_val,
  {dialect.varchar('ks_val')} AS ks_val,
  {dialect.varchar('n_old_total')} AS n_old,
  {dialect.varchar('n_new_total')} AS n_new
FROM (
  SELECT
    SUM({psi_term}) AS psi_val,
    MAX(ABS(cdf_old - cdf_new)) AS ks_val,
    MAX(tot_old) AS n_old_total,
    MAX(tot_new) AS n_new_total
  FROM (
    SELECT
      bin,
      n_old,
      n_new,
      tot_old,
      tot_new,
      {cdf_old} AS cdf_old,
      {cdf_new} AS cdf_new
    FROM (
      SELECT
        spine.bin AS bin,
        COALESCE(o.cnt, 0) AS n_old,
        COALESCE(n.cnt, 0) AS n_new,
        SUM(COALESCE(o.cnt, 0)) OVER () AS tot_old,
        SUM(COALESCE(n.cnt, 0)) OVER () AS tot_new
      FROM ({spine}) spine
      LEFT JOIN (
        SELECT {bin_expr} AS bin, COUNT(*) AS cnt
        FROM sameout_old
        WHERE {dialect.finite_numeric(ident)}
        GROUP BY 1
      ) o ON o.bin = spine.bin
      LEFT JOIN (
        SELECT {bin_expr} AS bin, COUNT(*) AS cnt
        FROM sameout_new
        WHERE {dialect.finite_numeric(ident)}
        GROUP BY 1
      ) n ON n.bin = spine.bin
    ) bins
  ) windowed
) scored
"""
    return (
        "SELECT 'numeric' AS kind, column_name, 'psi' AS metric, psi_val AS value FROM ("
        + inner
        + ") s1\nUNION ALL\n"
        "SELECT 'numeric' AS kind, column_name, 'ks' AS metric, ks_val AS value FROM ("
        + inner
        + ") s2\nUNION ALL\n"
        "SELECT 'numeric' AS kind, column_name, 'n_old' AS metric, n_old AS value FROM ("
        + inner
        + ") s3\nUNION ALL\n"
        "SELECT 'numeric' AS kind, column_name, 'n_new' AS metric, n_new AS value FROM ("
        + inner
        + ") s4"
    )


def _categorical_counts_sql(
    dialect: Dialect,
    name: str,
    ident: str,
    topk_values: Sequence[str],
) -> str:
    cat = f"COALESCE({dialect.varchar(ident)}, '__NULL__')"
    if topk_values:
        listed = ", ".join(_sql_str(v, dialect) for v in topk_values)
        bucket = f"CASE WHEN {cat} IN ({listed}) THEN {cat} ELSE '__OTHER__' END"
    else:
        bucket = cat
    return f"""
SELECT 'categorical' AS kind, {_sql_str(name, dialect)} AS column_name,
  {dialect.concat(_sql_str("old:", dialect), "bucket")} AS metric,
  {dialect.varchar("cnt")} AS value
FROM (
  SELECT {bucket} AS bucket, COUNT(*) AS cnt FROM sameout_old GROUP BY 1
) old_cat
UNION ALL
SELECT 'categorical' AS kind, {_sql_str(name, dialect)} AS column_name,
  {dialect.concat(_sql_str("new:", dialect), "bucket")} AS metric,
  {dialect.varchar("cnt")} AS value
FROM (
  SELECT {bucket} AS bucket, COUNT(*) AS cnt FROM sameout_new GROUP BY 1
) new_cat
"""


def infer_output_columns(sql: str, dialect: str) -> list[str] | None:
    tree = parse_one(strip_sql(sql), read=dialect)
    names = list(getattr(tree, "named_selects", []))
    if not names or any(name == "*" or name.endswith(".*") for name in names):
        return None
    return names


def _row_text(dialect: Dialect, alias: str) -> str:
    if dialect.name == "duckdb":
        return f"CAST({alias} AS VARCHAR)"
    if dialect.name == "postgres":
        return f"CAST({alias} AS TEXT)"
    if dialect.name == "snowflake":
        return f"TO_VARCHAR({alias})"
    return f"TO_JSON_STRING({alias})"


def compile_stage1_rowhash(
    old_sql: str, new_sql: str, *, dialect: str, key: Key | None = None
) -> str:
    d = get_dialect(dialect)
    old_enc = _row_text(d, "sameout_old")
    new_enc = _row_text(d, "sameout_new")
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
        stage1 = compile_stage1(
            old_sql, new_sql, cols, dialect=dialect, float_decimals=float_decimals, key=key
        )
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


def _sql_str(value: str, dialect: Dialect) -> str:
    return exp.Literal.string(value).sql(dialect=dialect.name)


def _num(value: float) -> str:
    return repr(float(value))


def _collapse(edges: Sequence[float]) -> list[float]:
    out: list[float] = []
    for edge in edges:
        value = float(edge)
        if not out or value > out[-1]:
            out.append(value)
    return out


def _finalize(sql: str, dialect: str) -> str:
    # Validate that sqlglot can parse the compiled statement for this dialect.
    parse_one(sql, read=dialect)
    return sql.strip() + "\n"
