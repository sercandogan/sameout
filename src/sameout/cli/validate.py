"""Validate argparse values with Pydantic models."""

from __future__ import annotations

import argparse
from typing import Any, cast

from pydantic import BaseModel, ValidationError

from sameout.cli.options import (
    CheckOptions,
    CliOptions,
    DbtListOptions,
    DbtResolveOptions,
    FuzzOptions,
    InitOptions,
    QueryOptions,
    SqlOptions,
)
from sameout.common.errors import UsageError

_MODELS: dict[str, type[BaseModel]] = {
    "check": CheckOptions,
    "diff": CheckOptions,
    "query": QueryOptions,
    "sql": SqlOptions,
    "fuzz": FuzzOptions,
    "init": InitOptions,
    "dbt.list": DbtListOptions,
    "dbt.resolve": DbtResolveOptions,
}


def validate_namespace(namespace: argparse.Namespace) -> CliOptions | None:
    raw = dict(vars(namespace))
    command = raw.get("command")
    if command is None:
        return None
    if command == "dbt":
        raw.setdefault("allow_nondeterministic", False)
        if raw.get("dbt_command") not in {"list", "resolve"}:
            raise UsageError("sameout dbt requires a subcommand: list or resolve")
    key = _validator_key(command, raw.get("dbt_command"))
    model = _MODELS.get(key)
    if model is None:
        raise UsageError(f"unknown command {command!r}")
    payload = _payload_for(model, raw)
    try:
        return cast(CliOptions, model.model_validate(payload))
    except ValidationError as exc:
        raise UsageError(_format_validation_error(exc)) from exc


def _validator_key(command: Any, dbt_command: Any) -> str:
    if command == "dbt":
        return f"dbt.{dbt_command}"
    return str(command)


def _payload_for(model: type[BaseModel], raw: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for name, field in model.model_fields.items():
        alias = field.alias or name
        if alias in raw:
            payload[alias] = raw[alias]
        elif name in raw:
            payload[name] = raw[name]
    return payload


def _format_validation_error(exc: ValidationError) -> str:
    error = exc.errors()[0]
    message = str(error.get("msg") or "invalid CLI value")
    if message.startswith("Value error, "):
        return message.removeprefix("Value error, ")
    loc = ".".join(str(part) for part in error.get("loc", ()))
    if loc:
        return f"invalid CLI value for {loc}: {message}"
    return message
