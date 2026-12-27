from pathlib import Path

import duckdb
import pytest

from sameout.adapters.duckdb import DuckDBAdapter
from sameout.cli import main
from sameout.common.errors import UnverifiedError, UsageError
from sameout.config.settings import Config
from sameout.engine.check import check_equivalence
from sameout.sqlgen.compile import compile_stage1, compile_stage2

OLD = "SELECT i AS id, i%7 AS amount, i%11 AS tax FROM range(1000) t(i)"
NEW = OLD.replace("i%7", "i%7+1")


def config(strategy, **kwargs):
    return Config.model_validate({"execution": {"strategy": strategy}, **kwargs})


@pytest.mark.parametrize("strategy", ["auto", "inline", "temporary", "wrong"])
def test_execution_config(tmp_path, monkeypatch, capsys, strategy):
    monkeypatch.chdir(tmp_path)
    Path("old.sql").write_text(OLD)
    Path("new.sql").write_text(NEW)
    Path("sameout.toml").write_text(f'[execution]\nstrategy = "{strategy}"\n')
    code = main(["query", "--old", "old.sql", "--new", "new.sql", "--db", ":memory:", "--key", "id"])
    assert code == (2 if strategy == "wrong" else 1)
    assert "Traceback" not in capsys.readouterr().err


@pytest.fixture
def tracked(monkeypatch):
    with duckdb.connect() as conn:
        adapter = DuckDBAdapter(":memory:", connection=conn)
        sql = []
        run = adapter._run

        def record(statement):
            sql.append(statement)
            return run(statement)

        monkeypatch.setattr(adapter, "_run", record)
        yield adapter, conn, sql


def assert_clean(conn):
    assert conn.execute("SELECT COUNT(*) FROM duckdb_tables() WHERE temporary").fetchone()[0] == 0


@pytest.mark.parametrize("new", [OLD, NEW])
def test_temporary_equivalence_and_cleanup(tracked, new):
    adapter, conn, sql = tracked
    opts = dict(key="id", where="id < 900", sample=50, exclude_columns=["tax"])
    expected = check_equivalence(OLD, new, adapter, config("inline", **opts))
    sql.clear()
    result = check_equivalence(OLD, new, adapter, config("temporary", **opts))
    assert result.to_dict() == expected.to_dict()
    creates = [q for q in sql if q.startswith("CREATE TEMP")]
    assert len(creates) == 2 and creates[0].split()[3] != creates[1].split()[3]
    assert all("MOD(" in q and "id < 900" in q and '"tax"' not in q for q in creates)
    assert all("range(1000)" not in q for q in sql if q.startswith("WITH"))
    assert_clean(conn)


@pytest.mark.parametrize("failure", ["second", "compare"])
def test_cleanup_after_failure(tracked, monkeypatch, failure):
    adapter, conn, sql = tracked
    run = adapter._run

    def fail(q):
        if (failure == "compare" and q.startswith("WITH")) or (
            failure == "second" and q.startswith("CREATE TEMP") and any(s.startswith("CREATE TEMP") for s in sql)
        ):
            raise UnverifiedError("forced timeout")
        return run(q)

    monkeypatch.setattr(adapter, "_run", fail)
    with pytest.raises(UnverifiedError, match="forced timeout"):
        check_equivalence(OLD, NEW, adapter, config("temporary"))
    assert_clean(conn)


def test_validate_before_materializing(tracked):
    adapter, conn, sql = tracked
    for bad in ["SELECT 1; SELECT 2", "SELECT random()", "DELETE FROM missing"]:
        assert check_equivalence(bad, OLD, adapter, config("temporary")).exit_code == 3
    assert check_equivalence(OLD, "SELECT 1 AS x", adapter, config("temporary")).exit_code == 1
    assert not any(q.startswith("CREATE") for q in sql)
    assert_clean(conn)


def test_auto_uses_plan_for_reducing_aggregation_only(tracked):
    adapter, conn, sql = tracked
    conn.execute("CREATE TABLE facts AS SELECT i%100 AS id, i%7 AS amount FROM range(1250000) t(i)")
    old = "SELECT id, SUM(amount) AS amount FROM facts GROUP BY id"
    new = "SELECT id, amount FROM facts WHERE id < 1"
    check_equivalence(old, old, adapter, Config())
    assert not any(q.startswith(("CREATE", "EXPLAIN")) for q in sql)
    sql.clear()
    result = check_equivalence(old, new, adapter, Config(key="id"))
    assert result.verdict == "changed"
    assert sum(q.startswith("CREATE TEMP") for q in sql) == 1
    assert_clean(conn)


def test_unsupported_adapter_stays_inline(tracked):
    adapter, _, _ = tracked

    class InlineOnly:
        dialect = "duckdb"
        execute = adapter.execute
        describe = adapter.describe

    assert check_equivalence(OLD, OLD, InlineOnly(), Config()).exit_code == 0
    with pytest.raises(UsageError, match="temporary"):
        check_equivalence(OLD, NEW, InlineOnly(), config("temporary"))


def test_aggregate_scans_are_shared():
    cols = [("id", "int"), ("amount", "int"), ("tax", "int")]
    first = compile_stage1(OLD, NEW, cols, dialect="duckdb", key="id", float_decimals=6)
    second = compile_stage2(OLD, NEW, cols, dialect="duckdb", key="id", include_totals=True, topk=20)
    for side in ("old", "new"):
        assert first.count(f"FROM sameout_{side}_h") == 1
        assert second.count(f"FROM sameout_{side} ") == 2


def test_multi_measure_pairs_share_grouping(adapter):
    from sameout.sqlgen.compile import compile_stage3

    sql = compile_stage3(
        "SELECT * FROM (VALUES (1,10,5.),(2,20,NULL),(3,30,7.)) t(id,x,y)",
        "SELECT * FROM (VALUES (1,12,4.),(2,19,8.),(3,30,7.)) t(id,x,y)",
        [("id", "int"), ("x", "int"), ("y", "float")],
        dialect="duckdb",
        key="id",
        edges={},
        topk_values={},
    )
    assert sql.count("GROUP BY k0") == 1
    pairs = {
        (r["column_name"], r["metric"]): float(r["value"])
        for r in adapter.execute(sql)
        if r["kind"] == "paired" and r["value"] is not None
    }
    assert pairs["x", "compared"] == 3 and pairs["y", "compared"] == 2
    assert pairs["x", "increased"] == 1 and pairs["y", "increased"] == 0
    assert pairs["x", "mean_delta"] == pytest.approx(1 / 3)
    assert pairs["y", "mean_delta"] == -0.5


def test_profile_preserves_empty_null_nonfinite_and_decimal_metrics(adapter):
    for empty in (True, False):
        query = """SELECT * FROM (VALUES (NULL, NULL), ('NaN'::DOUBLE, 3.00),
                   ('Infinity'::DOUBLE, 1.01), (4.0, 0.99)) t(x,y)"""
        if empty:
            query += " WHERE false"
        sql = compile_stage2(
            query, query, [("x", "float"), ("y", "float")], dialect="duckdb", key=None, include_totals=True, topk=20
        )
        profile = {(r["column_name"], r["metric"]): r["value"] for r in adapter.execute(sql) if r["side"] == "old"}
        assert float(profile["x", "null_rate"]) == (0 if empty else 0.25)
        assert float(profile["x", "nonfinite_rate"]) == (0 if empty else 0.5)
        if empty:
            assert profile["x", "mean"] is None and profile["y", "total"] is None
        else:
            assert float(profile["x", "mean"]) == 4 and float(profile["y", "total"]) == 5


def test_read_only_file_and_excluded_key(tmp_path):
    path = tmp_path / "input.duckdb"
    with duckdb.connect(str(path)) as conn:
        conn.execute(f"CREATE TABLE facts AS {OLD}")
    adapter = DuckDBAdapter(path)
    try:
        result = check_equivalence(
            "SELECT * FROM facts",
            "SELECT id+1 AS id, amount, tax FROM facts",
            adapter,
            config("temporary", key="id", exclude_columns=["id"]),
        )
        assert result.verdict == "changed"
        assert_clean(adapter._conn)
    finally:
        adapter.close()


def test_wide_profile_has_one_summary(adapter):
    cols = [(f"x{i}", "int") for i in range(34)]
    query = "SELECT " + ", ".join(f"1 AS {name}" for name, _ in cols)
    sql = compile_stage2(query, query, cols, dialect="duckdb", key="x33", topk=20, include_totals=True)
    rows = adapter.execute(sql)
    assert sum(r["kind"] == "table" for r in rows) == 2
    assert sum(r["kind"] == "key" for r in rows) == 6
    assert sum(r["metric"] == "total" for r in rows) == 66
    assert not any(r["metric"] == "total" and r["column_name"] == "x33" for r in rows)


def test_snowflake_temporary_requires_owned_session(monkeypatch):
    from sameout.adapters.snowflake import SnowflakeAdapter
    from sameout.adapters.temporary import temporary_table

    adapter = SnowflakeAdapter(connection=object())
    assert not adapter.supports_temporary
    monkeypatch.setattr(adapter, "_owns", True)
    assert adapter.supports_temporary
    statements = []
    monkeypatch.setattr(adapter, "execute", statements.append)
    with temporary_table(adapter, "SELECT 1") as source:
        name = source.removeprefix("SELECT * FROM ")
        assert name.startswith('"sameout_')
    assert statements == [f"CREATE TEMPORARY TABLE {name} AS SELECT 1", f"DROP TABLE {name}"]


def test_auto_skips_small_rollups_and_missing_estimates(tracked, monkeypatch):
    adapter, conn, sql = tracked
    conn.execute("CREATE TABLE small AS SELECT i%10 AS id, i AS amount FROM range(1000) t(i)")
    old = "SELECT id, SUM(amount) AS amount FROM small GROUP BY id"
    check_equivalence(old, old.replace("SUM(amount)", "SUM(amount)+1"), adapter, Config())
    assert not any(q.startswith("CREATE TEMP") for q in sql)

    def unsupported(q):
        raise UnverifiedError("EXPLAIN not supported")

    monkeypatch.setattr(adapter, "_run", unsupported)
    assert not adapter.prefers_temporary(old)


def test_sql_templates_preserve_braces_in_identifiers(adapter):
    name = "amount{old}'s"
    query = f"""SELECT 1 AS "{name}" """
    sql = compile_stage2(query, query, [(name, "int")], dialect="duckdb", key=None, topk=20)
    assert any(r["column_name"] == name for r in adapter.execute(sql))
