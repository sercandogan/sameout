from __future__ import annotations

import pytest
from sqlglot import parse_one

from sameout.sqlgen.compile import compile_stage1, compile_stage2, compile_stage3
from sameout.sqlgen.dialects import SUPPORTED_DIALECTS

COLS = [("order_id", "int"), ("amount", "float"), ("status", "string"), ("flag", "bool")]
OLD = "SELECT order_id, amount, status, flag FROM orders"
NEW = "SELECT order_id, amount, status, flag FROM orders WHERE amount > 1"
EDGES = {"order_id": [1.0, 10.0, 20.0], "amount": [3.0]}
TOPK = {"status": ["paid", "__NULL__"], "flag": ["T", "F"]}

NATIVE = {
    "duckdb": ("HASH(", "BIT_XOR(", "QUANTILE_CONT("),
    "postgres": ("MD5(", "BIT_XOR(", "PERCENTILE_CONT("),
    "snowflake": ("HASH(", "BITXOR_AGG(", "PERCENTILE_CONT("),
    "bigquery": ("FARM_FINGERPRINT(", "BIT_XOR(", "APPROX_QUANTILES("),
}


@pytest.mark.parametrize("dialect", SUPPORTED_DIALECTS)
def test_dialect_native_tokens_and_parse(dialect: str) -> None:
    s1 = compile_stage1(OLD, NEW, COLS, dialect=dialect, float_decimals=6)
    s2 = compile_stage2(OLD, NEW, COLS, dialect=dialect, key="order_id", topk=8)
    s3 = compile_stage3(OLD, NEW, COLS, dialect=dialect, edges=EDGES, topk_values=TOPK)
    hash_tok, xor_tok, quant_tok = NATIVE[dialect]
    assert hash_tok in s1
    assert xor_tok in s1
    assert quant_tok in s2
    for sql in (s1, s2, s3):
        parse_one(sql, read=dialect)
        assert "sameout_old" in sql
        assert "WITH" in sql


@pytest.mark.parametrize("dialect", SUPPORTED_DIALECTS)
def test_nested_cte_wrapper_parses(dialect: str) -> None:
    old = """
        WITH u AS (SELECT order_id, amount FROM orders)
        SELECT order_id, amount FROM u ORDER BY amount DESC LIMIT 3
    """
    sql = compile_stage1(
        old,
        old,
        [("order_id", "int"), ("amount", "float")],
        dialect=dialect,
        float_decimals=6,
    )
    parse_one(sql, read=dialect)
    assert "ORDER BY amount DESC LIMIT 3" in sql.replace("\n", " ")


@pytest.mark.parametrize("dialect", SUPPORTED_DIALECTS)
def test_composite_key_sql(dialect: str) -> None:
    key = ("order_id", "status")
    first = compile_stage1(OLD, NEW, COLS, dialect=dialect, key=key, float_decimals=6)
    second = compile_stage2(OLD, NEW, COLS, dialect=dialect, key=key, topk=8)
    for sql in (first, second):
        parse_one(sql, read=dialect)


def test_registry_resolves_aliases_and_distinct_implementations():
    from sameout.common.errors import UsageError
    from sameout.sqlgen.dialects import get_dialect

    implementations = {type(get_dialect(name)) for name in SUPPORTED_DIALECTS}
    assert len(implementations) == len(SUPPORTED_DIALECTS)
    for alias, canonical in (
        ("PG", "postgres"),
        ("postgresql", "postgres"),
        (" bq ", "bigquery"),
        ("google", "bigquery"),
    ):
        assert type(get_dialect(alias)) is type(get_dialect(canonical))
    with pytest.raises(UsageError, match="unsupported dialect"):
        get_dialect("unsupported")


@pytest.mark.parametrize("name", SUPPORTED_DIALECTS)
def test_dialect_impact_contract(name):
    from sameout.sqlgen.dialects import get_dialect

    dialect = get_dialect(name)
    assert dialect.name == name
    for sql in (
        dialect.wasserstein_sql("order amount", "int"),
        dialect.paired_sql(("order_id", "region"), "order amount", "int"),
    ):
        parse_one(sql, read=name)
        assert dialect.q("order amount") in sql
        assert ("BIGNUMERIC" if name == "bigquery" else "DECIMAL(38,0)") in sql
        assert "sameout_old" in sql and "sameout_new" in sql


def test_compiler_uses_full_dialect_overrides(monkeypatch):
    from sameout.sqlgen import compile as compiler
    from sameout.sqlgen.dialects import get_dialect

    dialect_type = type(get_dialect("postgres"))
    for method in ("wasserstein_sql", "paired_sql"):
        original = getattr(dialect_type, method)

        def override(self, *args, fn=original, marker=method):
            return f"/* customized {marker} */ " + fn(self, *args)

        monkeypatch.setattr(dialect_type, method, override)
    sql = compiler.compile_stage3(OLD, NEW, COLS, dialect="postgres", edges=EDGES, topk_values=TOPK, key="order_id")
    assert sql.count("customized wasserstein_sql") == sql.count("customized paired_sql") == 1


@pytest.mark.parametrize("method,metric", [("psi_sql", "psi"), ("ks_sql", "ks")])
def test_numeric_override_replaces_only_requested_query(adapter, monkeypatch, method, metric):
    from sameout.sqlgen.dialects import get_dialect

    def replacement(self, name, edges):
        assert name == "amount" and list(edges) == [0, 5, 10]
        return f"SELECT 'numeric' AS kind, 'amount' AS column_name, '{metric}' AS metric, '0.125' AS value"

    monkeypatch.setattr(type(get_dialect("duckdb")), method, replacement)
    sql = compile_stage3(
        "SELECT 2 AS amount",
        "SELECT 3 AS amount",
        [("amount", "int")],
        dialect="duckdb",
        edges={"amount": [0, 5, 10]},
        topk_values={},
    )
    rows = adapter.execute(sql)
    scores = {row["metric"]: float(row["value"]) for row in rows}
    assert len(rows) == len(scores) == 5
    assert scores[metric] == 0.125
    assert scores["ks" if metric == "psi" else "psi"] == 0
    assert scores["n_old"] == scores["n_new"] == scores["wasserstein_1"] == 1


@pytest.mark.parametrize("name", SUPPORTED_DIALECTS)
def test_complete_drift_and_profile_overrides(name, monkeypatch):
    from sameout.sqlgen.dialects import get_dialect

    cls = type(get_dialect(name))
    for method in ("numeric_drift_sql", "categorical_profile_sql", "categorical_counts_sql"):
        original = getattr(cls, method)

        def override(self, *args, fn=original, marker=method):
            return f"/* custom {marker} */ " + fn(self, *args)

        monkeypatch.setattr(cls, method, override)

    stage2 = compile_stage2(OLD, NEW, COLS, dialect=name, key=None, topk=2)
    stage3 = compile_stage3(OLD, NEW, COLS, dialect=name, edges=EDGES, topk_values=TOPK)
    assert stage2.count("custom categorical_profile_sql") == 4
    assert stage3.count("custom numeric_drift_sql") == 2
    assert stage3.count("custom categorical_counts_sql") == 2


def test_categorical_queries_can_replace_both_stages(adapter, monkeypatch):
    from sameout.config.settings import Config
    from sameout.engine.check import check_equivalence
    from sameout.sqlgen.dialects import get_dialect

    cls = type(get_dialect("duckdb"))
    sides = []

    def profile(self, side, name, topk):
        sides.append(side)
        assert name == "status" and topk > 0
        return f"SELECT '{side}' AS side, 'topk' AS kind, 'status' AS column_name, 'custom' AS metric, '2' AS value"

    def counts(self, name, topk_values):
        assert name == "status" and topk_values == ["custom"]
        return """
            SELECT 'categorical' AS kind, 'status' AS column_name, 'old:custom' AS metric, '2' AS value
            UNION ALL SELECT 'categorical', 'status', 'new:custom', '2'
        """

    monkeypatch.setattr(cls, "categorical_profile_sql", profile)
    monkeypatch.setattr(cls, "categorical_counts_sql", counts)
    result = check_equivalence("SELECT 'A' AS status", "SELECT 'B' AS status", adapter, Config())
    assert sorted(sides) == ["new", "old"]
    assert result.columns[0].psi == result.columns[0].js == 0
    assert result.rows.old_only == result.rows.new_only == 1
