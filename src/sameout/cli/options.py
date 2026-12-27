"""Validated CLI option models."""

from __future__ import annotations

from typing import Literal

from pydantic import ConfigDict, Field, model_validator

from sameout.common.keys import Key
from sameout.common.model import FrozenModel
from sameout.config.settings import ComparisonMode

OutputFormat = Literal["json", "text", "markdown"]
FuzzFormat = Literal["json", "text"]
AdapterName = Literal["duckdb", "postgres", "snowflake"]
DialectName = Literal["duckdb", "postgres", "snowflake", "bigquery"]


class DbtFlags(FrozenModel):
    dbt: bool = False
    dbt_project: str | None = None
    manifest: str | None = None
    base_manifest: str | None = None
    dbt_compile: bool = False
    profile: str | None = None
    target: str | None = None
    profiles_dir: str | None = None
    select: list[str] = Field(default_factory=list)


class CompareFlags(DbtFlags):
    verbose: bool = False
    mode: ComparisonMode | None = None
    db: str | None = None
    dsn: str | None = None
    adapter: AdapterName | None = None
    key: Key | None = None
    config: str | None = None
    format: OutputFormat = "text"
    allow_nondeterministic: bool = False
    timeout: float | None = Field(default=None, gt=0)
    where: str | None = None
    sample_by: Key | None = None
    sample: float | None = Field(default=None, gt=0, le=100)
    exclude_columns: list[str] | None = None
    emit_sql: bool = False
    dialect: DialectName | None = None


class CheckOptions(CompareFlags):
    command: Literal["check", "diff"]
    path: str | None = None
    base: str


class QueryOptions(CompareFlags):
    command: Literal["query"]
    old: str
    new: str


class SqlOptions(DbtFlags):
    command: Literal["sql"]
    path: str | None = None
    old: str | None = None
    new: str | None = None
    base: str | None = None
    dialect: DialectName | None = None
    key: Key | None = None
    config: str | None = None
    allow_nondeterministic: bool = False
    timeout: float | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def require_sql_inputs(self) -> SqlOptions:
        if self.old and self.new:
            return self
        if self.path and self.base:
            return self
        if self.select and self.base:
            return self
        raise ValueError("this command requires --old and --new, a path plus --base, or --select plus --base")


class FuzzOptions(DbtFlags):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    command: Literal["fuzz"]
    path: str | None = None
    old: str | None = None
    new: str | None = None
    base: str | None = None
    schema_path: str | None = Field(default=None, alias="schema")
    db: str | None = None
    max_examples: int = 50
    seed: int = 0
    format: FuzzFormat = "text"
    config: str | None = None
    allow_nondeterministic: bool = False
    timeout: float | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def require_sql_inputs(self) -> FuzzOptions:
        if self.old and self.new:
            return self
        if self.path and self.base:
            return self
        if self.select and self.base:
            return self
        raise ValueError("this command requires --old and --new, a path plus --base, or --select plus --base")


class InitOptions(FrozenModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    command: Literal["init"]
    force: bool = False


class DbtListOptions(DbtFlags):
    command: Literal["dbt"]
    dbt_command: Literal["list"]
    config: str | None = None
    allow_nondeterministic: bool = False
    timeout: float | None = Field(default=None, gt=0)


class DbtResolveOptions(DbtFlags):
    command: Literal["dbt"]
    dbt_command: Literal["resolve"]
    path: str | None = None
    config: str | None = None
    allow_nondeterministic: bool = False
    timeout: float | None = Field(default=None, gt=0)


CliOptions = (
    CheckOptions
    | QueryOptions
    | SqlOptions
    | FuzzOptions
    | InitOptions
    | DbtListOptions
    | DbtResolveOptions
)
