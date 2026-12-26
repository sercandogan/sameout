from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from sameout.adapters import open_adapter
from sameout.adapters.snowflake import (
    MISSING_EXTRA,
    SnowflakeAdapter,
    connect_kwargs,
    load_private_key,
    normalize_snowflake_type,
    parse_snowflake_dsn,
    resolve_snowflake_settings,
    settings_from_env,
)
from sameout.common.errors import UnverifiedError, UsageError
from sameout.config.settings import load_config
from sameout.engine.check import check_equivalence


class FakeCursor:
    def __init__(self, conn: FakeConnection) -> None:
        self.conn = conn
        self.description: list[tuple[Any, ...]] | None = None
        self._rows: list[tuple[Any, ...]] = []

    def execute(self, sql: str) -> None:
        self.conn.queries.append(sql)
        if self.conn.fail_with is not None:
            raise self.conn.fail_with
        lowered = sql.lower()
        if "limit 0" in lowered and "sameout_schema" in lowered:
            self.description = list(self.conn.describe_columns)
            self._rows = []
            return
        if "old_n" in lowered and "new_n" in lowered:
            self.description = [
                ("ROW_MISMATCHES", 0, None, None, 18, 0, True),
                ("OLD_N", 0, None, None, 18, 0, True),
                ("NEW_N", 0, None, None, 18, 0, True),
                ("OLD_SUM1", 2, None, None, None, None, True),
                ("OLD_SUM2", 2, None, None, None, None, True),
                ("OLD_XOR1", 2, None, None, None, None, True),
                ("OLD_XOR2", 2, None, None, None, None, True),
                ("NEW_SUM1", 2, None, None, None, None, True),
                ("NEW_SUM2", 2, None, None, None, None, True),
                ("NEW_XOR1", 2, None, None, None, None, True),
                ("NEW_XOR2", 2, None, None, None, None, True),
            ]
            if self.conn.identical:
                self._rows = [(0, 3, 3, "10", "11", "12", "13", "10", "11", "12", "13")]
            else:
                self._rows = [(2, 3, 1, "10", "11", "12", "13", "99", "98", "97", "96")]
            return
        if "column_name" in lowered and "metric" in lowered and "side" in lowered:
            self.description = [
                ("SIDE", 2, None, None, None, None, True),
                ("KIND", 2, None, None, None, None, True),
                ("COLUMN_NAME", 2, None, None, None, None, True),
                ("METRIC", 2, None, None, None, None, True),
                ("VALUE", 2, None, None, None, None, True),
            ]
            self._rows = _stage2_rows(self.conn)
            return
        if "psi" in lowered or "categorical" in lowered or "'none'" in lowered:
            self.description = [
                ("KIND", 2, None, None, None, None, True),
                ("COLUMN_NAME", 2, None, None, None, None, True),
                ("METRIC", 2, None, None, None, None, True),
                ("VALUE", 2, None, None, None, None, True),
            ]
            self._rows = [
                ("numeric", "AMOUNT", "psi", "0.4"),
                ("numeric", "AMOUNT", "ks", "0.5"),
                ("numeric", "AMOUNT", "n_old", "3"),
                ("numeric", "AMOUNT", "n_new", "1"),
            ]
            return
        self.description = list(self.conn.value_columns)
        self._rows = list(self.conn.value_rows)
        self.conn.fetched_raw_rows += len(self._rows)

    def fetchall(self) -> list[tuple[Any, ...]]:
        self.conn.fetchall_calls += 1
        return list(self._rows)

    def __enter__(self) -> FakeCursor:
        return self

    def __exit__(self, *args: object) -> None:
        return None


class FakeConnection:
    def __init__(self) -> None:
        self.queries: list[str] = []
        self.fetchall_calls = 0
        self.fetched_raw_rows = 0
        self.identical = True
        self.fail_with: Exception | None = None
        self.closed = False
        self.describe_columns = [
            ("ORDER_ID", 0, None, None, 38, 0, True),
            ("AMOUNT", 0, None, None, 12, 2, True),
            ("PAYLOAD", 5, None, None, None, None, True),
            ("CREATED_AT", 8, None, None, None, None, True),
        ]
        self.value_columns = [
            ("AMOUNT", 0, None, None, 12, 2, True),
            ("CREATED_AT", 8, None, None, None, None, True),
            ("PAYLOAD", 5, None, None, None, None, True),
        ]
        self.value_rows = [(Decimal("12.50"), "2024-01-02 03:04:05", '{"ok": true}')]

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def close(self) -> None:
        self.closed = True


def _stage2_rows(conn: FakeConnection) -> list[tuple[Any, ...]]:
    rows: list[tuple[Any, ...]] = []
    for side, n, mean in (("old", "3", "10"), ("new", "1", "30")):
        rows.extend(
            [
                (side, "table", "", "n", n),
                (side, "column", "ORDER_ID", "null_rate", "0"),
                (side, "column", "ORDER_ID", "n_distinct", n),
                (side, "column", "ORDER_ID", "min", "1"),
                (side, "column", "ORDER_ID", "max", n),
                (side, "column", "ORDER_ID", "mean", "2"),
                (side, "column", "ORDER_ID", "std", "1"),
                (side, "column", "AMOUNT", "null_rate", "0"),
                (side, "column", "AMOUNT", "n_distinct", n),
                (side, "column", "AMOUNT", "min", "10"),
                (side, "column", "AMOUNT", "max", mean),
                (side, "column", "AMOUNT", "mean", mean),
                (side, "column", "AMOUNT", "std", "1"),
                (side, "column", "AMOUNT", "nonfinite_rate", "0"),
                (side, "quantile", "AMOUNT", "q0", "10"),
                (side, "quantile", "AMOUNT", "q5", "12"),
                (side, "quantile", "AMOUNT", "q10", mean),
                (side, "column", "PAYLOAD", "null_rate", "0"),
                (side, "column", "PAYLOAD", "n_distinct", "1"),
                (side, "topk", "PAYLOAD", '{"ok": true}', "3"),
                (side, "column", "CREATED_AT", "null_rate", "0"),
                (side, "column", "CREATED_AT", "n_distinct", "1"),
                (side, "topk", "CREATED_AT", "2024-01-02 03:04:05", "3"),
            ]
        )
    _ = conn
    return rows


def test_parse_percent_decoded_dsn() -> None:
    settings = parse_snowflake_dsn(
        "snowflake://user%40corp:p%40ss%3Aword@xy12345.us-east-1/ANALYTICS/PUBLIC"
        "?warehouse=WH&role=ANALYST&authenticator=snowflake"
    )
    assert settings.user == "user@corp"
    assert settings.password == "p@ss:word"
    assert settings.account == "xy12345.us-east-1"
    assert settings.database == "ANALYTICS"
    assert settings.schema_name == "PUBLIC"
    assert settings.warehouse == "WH"
    assert settings.role == "ANALYST"
    assert settings.authenticator == "snowflake"
    redacted = settings.redacted()
    assert redacted["password"] == "***"
    assert "p@ss:word" not in str(redacted)


def test_env_fallback_and_merge_order(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SNOWFLAKE_ACCOUNT", "env_account")
    monkeypatch.setenv("SNOWFLAKE_USER", "env_user")
    monkeypatch.setenv("SNOWFLAKE_PASSWORD", "env_secret")
    monkeypatch.setenv("SNOWFLAKE_WAREHOUSE", "ENV_WH")
    env = settings_from_env()
    assert env.account == "env_account"
    merged = resolve_snowflake_settings(
        dsn="snowflake://dsn_user:dsn_secret@dsn_account/DB/SCH?warehouse=DSN_WH",
        toml=env,
    )
    assert merged.account == "dsn_account"
    assert merged.user == "dsn_user"
    assert merged.password == "dsn_secret"
    assert merged.warehouse == "DSN_WH"
    from_env = resolve_snowflake_settings()
    assert from_env.account == "env_account"
    assert from_env.user == "env_user"


def test_oauth_and_externalbrowser_do_not_require_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SNOWFLAKE_PASSWORD", raising=False)
    monkeypatch.setenv("SNOWFLAKE_ACCOUNT", "acct")
    monkeypatch.setenv("SNOWFLAKE_USER", "analyst")
    monkeypatch.setenv("SNOWFLAKE_AUTHENTICATOR", "externalbrowser")
    settings = resolve_snowflake_settings()
    assert settings.authenticator == "externalbrowser"
    monkeypatch.setenv("SNOWFLAKE_AUTHENTICATOR", "oauth")
    monkeypatch.setenv("SNOWFLAKE_TOKEN", "tok_secret")
    oauth = resolve_snowflake_settings()
    kwargs = connect_kwargs(oauth, timeout_s=12)
    assert kwargs["token"] == "tok_secret"
    assert kwargs["session_parameters"]["QUERY_TAG"] == "sameout"
    assert kwargs["session_parameters"]["STATEMENT_TIMEOUT_IN_SECONDS"] == 12


def test_key_pair_auth_loads_private_key(tmp_path: Path) -> None:
    crypto = pytest.importorskip("cryptography")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.BestAvailableEncryption(b"phrase"),
    )
    path = tmp_path / "rsa_key.p8"
    path.write_bytes(pem)
    der = load_private_key(str(path), passphrase="phrase")
    assert isinstance(der, bytes) and der
    settings = resolve_snowflake_settings(
        dsn=f"snowflake://analyst@acct/DB/SCH?private_key_path={path}&private_key_passphrase=phrase"
    )
    kwargs = connect_kwargs(settings, timeout_s=5)
    assert "password" not in kwargs
    assert isinstance(kwargs["private_key"], bytes)
    _ = crypto


def test_missing_dependency_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "snowflake", None)
    monkeypatch.setitem(sys.modules, "snowflake.connector", None)
    with pytest.raises(UsageError, match="sameout\\[snowflake\\]"):
        SnowflakeAdapter(
            settings=resolve_snowflake_settings(
                dsn="snowflake://u:p@acct/DB/SCH",
            )
        )
    assert "pip install" in MISSING_EXTRA


def test_normalize_types_and_values() -> None:
    assert normalize_snowflake_type(0, precision=12, scale=2) == "NUMBER(12,2)"
    assert normalize_snowflake_type(0, precision=38, scale=0) == "NUMBER(38,0)"
    assert normalize_snowflake_type(1) == "FLOAT"
    assert normalize_snowflake_type(8) == "TIMESTAMP_NTZ"
    assert normalize_snowflake_type(6) == "TIMESTAMP_LTZ"
    assert normalize_snowflake_type(7) == "TIMESTAMP_TZ"
    assert normalize_snowflake_type(5) == "VARIANT"
    assert normalize_snowflake_type(9) == "OBJECT"
    assert normalize_snowflake_type(10) == "ARRAY"
    conn = FakeConnection()
    adapter = SnowflakeAdapter(connection=conn, timeout_s=9)
    described = adapter.describe("SELECT order_id, amount, payload, created_at FROM orders")
    assert described[0] == ("ORDER_ID", "NUMBER(38,0)")
    assert described[1] == ("AMOUNT", "NUMBER(12,2)")
    assert described[2][1] == "VARIANT"
    assert described[3][1] == "TIMESTAMP_NTZ"
    rows = adapter.execute("SELECT amount, created_at, payload FROM orders")
    assert rows[0]["amount"] == 12.5
    assert rows[0]["created_at"] == "2024-01-02 03:04:05"
    assert rows[0]["payload"] == '{"ok": true}'
    assert conn.queries[0].endswith("LIMIT 0")


def test_three_stage_pushdown_never_downloads_raw_rows() -> None:
    conn = FakeConnection()
    adapter = SnowflakeAdapter(connection=conn)
    result = check_equivalence(
        "SELECT order_id, amount, payload, created_at FROM orders",
        "SELECT order_id, amount, payload, created_at FROM orders",
        adapter,
    )
    assert result.verdict == "identical"
    assert result.dialect == "snowflake"
    assert result.stages_run == [1]
    assert conn.fetched_raw_rows == 0
    describe_queries = [q for q in conn.queries if "sameout_schema" in q]
    stage_queries = [q for q in conn.queries if "sameout_schema" not in q]
    assert len(describe_queries) == 2
    assert all(q.rstrip().endswith("LIMIT 0") for q in describe_queries)
    assert len(stage_queries) == 1
    assert "HASH(" in stage_queries[0]
    assert "BITXOR_AGG" in stage_queries[0]
    assert '"ORDER_ID"' in stage_queries[0]


def test_changed_queries_run_all_stages() -> None:
    conn = FakeConnection()
    conn.identical = False
    adapter = SnowflakeAdapter(connection=conn)
    result = check_equivalence(
        "SELECT order_id, amount, payload, created_at FROM orders",
        "SELECT order_id, amount, payload, created_at FROM orders WHERE amount > 20",
        adapter,
    )
    assert result.verdict == "changed"
    assert result.stages_run == [1, 2, 3]
    stage_queries = [q for q in conn.queries if "sameout_schema" not in q]
    assert len(stage_queries) == 3
    assert conn.fetched_raw_rows == 0


def test_error_propagation_and_timeout() -> None:
    conn = FakeConnection()
    conn.fail_with = RuntimeError("SQL compilation error: invalid identifier FOO")
    adapter = SnowflakeAdapter(connection=conn)
    with pytest.raises(UnverifiedError, match="Snowflake"):
        adapter.execute("SELECT 1")
    conn.fail_with = RuntimeError("Statement reached its statement or warehouse timeout")
    with pytest.raises(UnverifiedError, match="timed out"):
        adapter.describe("SELECT 1 AS x")


def test_toml_snowflake_section(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SNOWFLAKE_ACCOUNT", raising=False)
    path = tmp_path / "sameout.toml"
    path.write_text(
        "\n".join(
            [
                "[snowflake]",
                'account = "toml_acct"',
                'user = "toml_user"',
                'password = "toml_secret"',
                'warehouse = "TOML_WH"',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    cfg = load_config(path)
    settings = resolve_snowflake_settings(toml=cfg.snowflake, environ={})
    assert settings.account == "toml_acct"
    assert settings.warehouse == "TOML_WH"
    assert settings.redacted()["password"] == "***"


def test_open_adapter_snowflake_dsn_without_driver(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "snowflake", None)
    monkeypatch.setitem(sys.modules, "snowflake.connector", None)
    with pytest.raises(UsageError, match="sameout\\[snowflake\\]"):
        open_adapter("snowflake://u:p@acct/DB/SCH", adapter="snowflake")
