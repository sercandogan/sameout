"""Read-only Snowflake adapter. Requires the optional extra sameout[snowflake]."""

from __future__ import annotations

import os
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from pydantic import Field, field_validator

from sameout.common.errors import UnverifiedError, UsageError
from sameout.common.model import FrozenModel
from sameout.sqlgen.safety import strip_sql

MISSING_EXTRA = "Snowflake support requires the optional extra: pip install 'sameout[snowflake]'"

# snowflake.connector.constants type codes
_TYPE_NAMES = {
    0: "NUMBER",
    1: "FLOAT",
    2: "TEXT",
    3: "DATE",
    4: "TIMESTAMP",
    5: "VARIANT",
    6: "TIMESTAMP_LTZ",
    7: "TIMESTAMP_TZ",
    8: "TIMESTAMP_NTZ",
    9: "OBJECT",
    10: "ARRAY",
    11: "BINARY",
    12: "TIME",
    13: "BOOLEAN",
}

_SECRET_FIELDS = (
    "password",
    "private_key_passphrase",
    "token",
    "passcode",
)


class SnowflakeSettings(FrozenModel):
    account: str | None = None
    user: str | None = None
    password: str | None = None
    warehouse: str | None = None
    database: str | None = None
    schema_name: str | None = Field(default=None, alias="schema")
    role: str | None = None
    authenticator: str | None = None
    private_key_path: str | None = None
    private_key_passphrase: str | None = None
    token: str | None = None

    @field_validator("*", mode="before")
    @classmethod
    def empty_as_none(cls, value: Any) -> Any:
        if value == "":
            return None
        return value

    def merged(self, other: SnowflakeSettings) -> SnowflakeSettings:
        updates: dict[str, Any] = {}
        for name in type(self).model_fields:
            value = getattr(other, name)
            if value not in (None, ""):
                updates[name] = value
        return self.model_copy(update=updates) if updates else self

    def redacted(self) -> dict[str, str | None]:
        out: dict[str, str | None] = {}
        dumped = self.model_dump(by_alias=True)
        for name, value in dumped.items():
            if name in _SECRET_FIELDS and value:
                out[name] = "***"
            else:
                out[name] = value
        return out


def parse_snowflake_dsn(dsn: str) -> SnowflakeSettings:
    text = dsn.strip()
    if not text.lower().startswith("snowflake://"):
        raise UsageError("Snowflake DSN must start with snowflake://")
    parsed = urlparse(text)
    if parsed.scheme.lower() != "snowflake":
        raise UsageError("Snowflake DSN must start with snowflake://")
    user = unquote(parsed.username) if parsed.username else None
    password = unquote(parsed.password) if parsed.password else None
    account = unquote(parsed.hostname) if parsed.hostname else None
    path_parts = [unquote(part) for part in parsed.path.split("/") if part]
    database = path_parts[0] if path_parts else None
    schema = path_parts[1] if len(path_parts) > 1 else None
    query = {key.lower(): values[-1] for key, values in parse_qs(parsed.query, keep_blank_values=True).items()}
    authenticator = _query_value(query, "authenticator")
    token = _query_value(query, "token")
    return SnowflakeSettings(
        account=account or _query_value(query, "account"),
        user=user or _query_value(query, "user"),
        password=password or _query_value(query, "password"),
        warehouse=_query_value(query, "warehouse"),
        database=database or _query_value(query, "database"),
        schema_name=schema or _query_value(query, "schema"),
        role=_query_value(query, "role"),
        authenticator=authenticator,
        private_key_path=_query_value(query, "private_key_path"),
        private_key_passphrase=_query_value(query, "private_key_passphrase"),
        token=token,
    )


def settings_from_env(environ: Mapping[str, str] | None = None) -> SnowflakeSettings:
    env: Mapping[str, str] = environ if environ is not None else os.environ
    return SnowflakeSettings(
        account=_env(env, "SNOWFLAKE_ACCOUNT"),
        user=_env(env, "SNOWFLAKE_USER"),
        password=_env(env, "SNOWFLAKE_PASSWORD"),
        warehouse=_env(env, "SNOWFLAKE_WAREHOUSE"),
        database=_env(env, "SNOWFLAKE_DATABASE"),
        schema_name=_env(env, "SNOWFLAKE_SCHEMA"),
        role=_env(env, "SNOWFLAKE_ROLE"),
        authenticator=_env(env, "SNOWFLAKE_AUTHENTICATOR"),
        private_key_path=_env(env, "SNOWFLAKE_PRIVATE_KEY_PATH"),
        private_key_passphrase=_env(env, "SNOWFLAKE_PRIVATE_KEY_PASSPHRASE"),
        token=_env(env, "SNOWFLAKE_TOKEN") or _env(env, "SNOWFLAKE_OAUTH_TOKEN"),
    )


def resolve_snowflake_settings(
    *,
    dsn: str | None = None,
    toml: SnowflakeSettings | None = None,
    profile: SnowflakeSettings | None = None,
    environ: Mapping[str, str] | None = None,
) -> SnowflakeSettings:
    settings = SnowflakeSettings()
    if profile is not None:
        settings = settings.merged(profile)
    if toml is not None:
        settings = settings.merged(toml)
    settings = settings.merged(settings_from_env(environ))
    if dsn:
        settings = settings.merged(parse_snowflake_dsn(dsn))
    if not settings.account:
        raise UsageError(
            "Snowflake account is required via snowflake:// DSN, SNOWFLAKE_ACCOUNT, "
            "[snowflake] in sameout.toml, or the active dbt profiles.yml target"
        )
    authenticator = (settings.authenticator or "").lower()
    if authenticator in {"externalbrowser", "oauth", "username_password_mfa"}:
        return settings
    if settings.private_key_path:
        return settings
    if not settings.user:
        raise UsageError("Snowflake user is required via DSN, SNOWFLAKE_USER, or [snowflake] user")
    if not settings.password and authenticator not in {"oauth", "externalbrowser"}:
        raise UsageError(
            "Snowflake password or key-pair auth is required (SNOWFLAKE_PASSWORD or SNOWFLAKE_PRIVATE_KEY_PATH)"
        )
    return settings


def connect_kwargs(settings: SnowflakeSettings, timeout_s: float) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "account": settings.account,
        "session_parameters": {
            "QUERY_TAG": "sameout",
            "STATEMENT_TIMEOUT_IN_SECONDS": max(1, int(timeout_s)),
        },
    }
    for field, attr in (
        ("user", "user"),
        ("password", "password"),
        ("warehouse", "warehouse"),
        ("database", "database"),
        ("schema", "schema_name"),
        ("role", "role"),
        ("authenticator", "authenticator"),
        ("token", "token"),
    ):
        value = getattr(settings, attr)
        if value:
            kwargs[field] = value
    if settings.private_key_path:
        kwargs["private_key"] = load_private_key(
            settings.private_key_path, passphrase=settings.private_key_passphrase
        )
        kwargs.pop("password", None)
    return kwargs


def load_private_key(path: str, passphrase: str | None = None) -> bytes:
    key_path = Path(path)
    if not key_path.is_file():
        raise UsageError(f"Snowflake private key not found: {path}")
    try:
        from cryptography.hazmat.primitives import serialization
    except ImportError as exc:
        raise UsageError(
            "Snowflake key-pair auth requires cryptography, installed with sameout[snowflake]"
        ) from exc
    raw = key_path.read_bytes()
    password = passphrase.encode("utf-8") if passphrase else None
    try:
        key = serialization.load_pem_private_key(raw, password=password)
    except Exception as exc:  # noqa: BLE001
        raise UsageError(f"cannot load Snowflake private key from {path}") from exc
    return key.private_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )


def normalize_snowflake_type(
    type_code: Any,
    precision: Any = None,
    scale: Any = None,
    name: str | None = None,
) -> str:
    if isinstance(type_code, str) and type_code and not type_code.isdigit():
        label = type_code.upper()
    else:
        try:
            label = _TYPE_NAMES.get(int(type_code), str(name or type_code or "TEXT"))
        except (TypeError, ValueError):
            label = str(name or type_code or "TEXT")
    label = label.upper()
    if label in {"FIXED", "NUMERIC", "NUMBER", "DECIMAL"}:
        if scale in (0, "0") and precision not in (None, ""):
            return f"NUMBER({precision},0)"
        if precision not in (None, "") and scale not in (None, ""):
            return f"NUMBER({precision},{scale})"
        return "NUMBER"
    if label in {"REAL", "FLOAT", "DOUBLE", "FLOAT8"}:
        return "FLOAT"
    if label in {"STRING", "VARCHAR", "CHAR", "TEXT"}:
        return "TEXT"
    if label in {"TIMESTAMP", "TIMESTAMP_NTZ", "DATETIME"}:
        return "TIMESTAMP_NTZ"
    if label in {"TIME", "TIMESTAMP_TZ", "DATE", "TIMESTAMP_LTZ", "VARIANT", "BOOLEAN", "OBJECT", "ARRAY"}:
        return label
    return label


class SnowflakeAdapter:
    dialect = "snowflake"

    def __init__(
        self,
        dsn: str | None = None,
        *,
        timeout_s: float = 30.0,
        settings: SnowflakeSettings | None = None,
        connection: Any | None = None,
    ) -> None:
        self.timeout_s = timeout_s
        self._owns = connection is None
        if connection is not None:
            self._conn = connection
            return
        try:
            import snowflake.connector  # type: ignore[import-not-found]
        except ImportError as exc:
            raise UsageError(MISSING_EXTRA) from exc
        resolved = settings or resolve_snowflake_settings(dsn=dsn)
        kwargs = connect_kwargs(resolved, timeout_s=timeout_s)
        try:
            self._conn = snowflake.connector.connect(**kwargs)
        except Exception as exc:  # noqa: BLE001
            raise UsageError(f"cannot connect to Snowflake: {_redact(str(exc), resolved)}") from exc

    @property
    def supports_temporary(self) -> bool:
        # DDL can commit a transaction. Never issue it on a borrowed session.
        return self._owns

    def execute(self, sql: str) -> list[dict[str, Any]]:
        try:
            with self._conn.cursor() as cur:
                cur.execute(sql)
                if cur.description is None:
                    return []
                columns = [_column_name(item) for item in cur.description]
                rows = cur.fetchall()
        except Exception as exc:  # noqa: BLE001
            message = str(exc).lower()
            if "timeout" in message or "statement reached its statement or warehouse timeout" in message:
                raise UnverifiedError(f"query timed out after {self.timeout_s}s") from exc
            raise UnverifiedError(f"Snowflake execution failed: {exc}") from exc
        out: list[dict[str, Any]] = []
        for row in rows:
            item = {
                _metric_key(columns[i]): _normalize_value(row[i]) for i in range(len(columns))
            }
            out.append(item)
        return out

    def describe(self, sql: str) -> list[tuple[str, str]]:
        wrapped = f"SELECT * FROM (\n{strip_sql(sql)}\n) AS sameout_schema LIMIT 0"
        try:
            with self._conn.cursor() as cur:
                cur.execute(wrapped)
                if cur.description is None:
                    return []
                described = [_describe_column(item) for item in cur.description]
                cur.fetchall()
        except Exception as exc:  # noqa: BLE001
            message = str(exc).lower()
            if "timeout" in message or "statement reached its statement or warehouse timeout" in message:
                raise UnverifiedError(f"query timed out after {self.timeout_s}s") from exc
            raise UnverifiedError(f"Snowflake describe failed: {exc}") from exc
        names = [n for n, _ in described]
        if len(names) != len(set(names)):
            raise UnverifiedError("query output has duplicate column names")
        return described

    def close(self) -> None:
        if self._owns:
            self._conn.close()


def _describe_column(item: Any) -> tuple[str, str]:
    name = _column_name(item)
    type_code = item[1] if isinstance(item, (tuple, list)) and len(item) > 1 else getattr(item, "type_code", None)
    precision = item[4] if isinstance(item, (tuple, list)) and len(item) > 4 else getattr(item, "precision", None)
    scale = item[5] if isinstance(item, (tuple, list)) and len(item) > 5 else getattr(item, "scale", None)
    type_name = None if isinstance(item, (tuple, list)) else getattr(item, "name", None)
    return name, normalize_snowflake_type(type_code, precision=precision, scale=scale, name=type_name)


def _column_name(item: Any) -> str:
    if isinstance(item, (tuple, list)):
        return str(item[0])
    name = getattr(item, "name", None)
    return str(name) if name is not None else str(item)


def _metric_key(name: str) -> str:
    if name.isupper() or name.islower():
        return name.lower()
    return name


def _normalize_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
    return value


def _query_value(query: dict[str, str], key: str) -> str | None:
    value = query.get(key)
    if value is None or value == "":
        return None
    return unquote(value)


def _env(env: Mapping[str, str], key: str) -> str | None:
    value = env.get(key)
    if value is None or value == "":
        return None
    return value


def _redact(message: str, settings: SnowflakeSettings) -> str:
    redacted = message
    for field in _SECRET_FIELDS:
        secret = getattr(settings, field)
        if secret:
            redacted = redacted.replace(str(secret), "***")
    return redacted
