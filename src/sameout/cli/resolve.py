"""Resolve config, dbt projects, SQL pairs, and warehouse connections."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from sameout.adapters import open_adapter
from sameout.cli.options import CheckOptions
from sameout.common.errors import UsageError
from sameout.config.settings import Config, load_config
from sameout.dbt.resolve import (
    DbtProject,
    compile_base_model,
    emit_warnings,
    find_dbt_project,
    is_model_sql,
    resolve_model_sql,
    select_models,
)
from sameout.engine.check import check_equivalence
from sameout.engine.models import CheckResult, Finding
from sameout.git.repo import SqlChange, change_for_path, git_root, git_show, list_sql_changes, repo_relative
from sameout.profiles.runtime import RuntimeConnection, resolve_runtime_connection
from sameout.sqlgen.compile import apply_query_scope, compile_emit_sql
from sameout.sqlgen.safety import guard_sql, strip_sql


class ConfigSource(Protocol):
    @property
    def config(self) -> str | None: ...

    @property
    def allow_nondeterministic(self) -> bool: ...

    @property
    def timeout(self) -> float | None: ...


class DbtSource(Protocol):
    @property
    def dbt(self) -> bool: ...

    @property
    def dbt_project(self) -> str | None: ...

    @property
    def manifest(self) -> str | None: ...

    @property
    def base_manifest(self) -> str | None: ...

    @property
    def dbt_compile(self) -> bool: ...

    @property
    def profile(self) -> str | None: ...

    @property
    def target(self) -> str | None: ...

    @property
    def profiles_dir(self) -> str | None: ...

    @property
    def select(self) -> list[str]: ...


class SqlPairSource(DbtSource, Protocol):
    @property
    def path(self) -> str | None: ...

    @property
    def old(self) -> str | None: ...

    @property
    def new(self) -> str | None: ...

    @property
    def base(self) -> str | None: ...


def _cli_exclude_columns(options: ConfigSource) -> list[str] | None:
    raw = getattr(options, "exclude_columns", None)
    if not raw:
        return None
    return list(raw)


def config_from_options(options: ConfigSource, *, search_from: Path | None = None) -> Config:
    cfg = load_config(options.config, search_from=search_from)
    return cfg.merged(
        allow_nondeterministic=options.allow_nondeterministic or None,
        require_key=True,
        timeout_s=options.timeout,
        where=getattr(options, "where", None),
        sample=getattr(options, "sample", None),
        exclude_columns=_cli_exclude_columns(options),
    )


def dbt_project(
    options: DbtSource,
    cfg: Config,
    *,
    search_from: Path,
    required: bool = False,
) -> DbtProject | None:
    explicit = options.dbt_project or cfg.dbt.project_dir
    force = bool(options.dbt or explicit or options.manifest or required)
    project = find_dbt_project(search_from, explicit=explicit)
    if project is None and force:
        raise UsageError("dbt project not found; pass --dbt-project or run inside a dbt repo")
    if project is not None and cfg.dbt.schema_name:
        project = project.model_copy(update={"schema_name": cfg.dbt.schema_name})
    return project


def manifest_path(options: DbtSource, cfg: Config) -> str | None:
    return options.manifest or cfg.dbt.manifest or None


def compile_flag(options: DbtSource, cfg: Config) -> bool:
    return bool(options.dbt_compile or cfg.dbt.compile)


def check_changes(
    path: str | None,
    base: str,
    root: Path,
    project: DbtProject | None,
    options: DbtSource,
    cfg: Config,
) -> list[SqlChange]:
    if path:
        rel = repo_relative((root / path) if not Path(path).is_absolute() else Path(path), root)
        return [change_for_path(base, rel, root=root)]
    selectors = options.select
    if selectors:
        if project is None:
            raise UsageError("--select requires a dbt project")
        selected = select_models(project, selectors, manifest=manifest_path(options, cfg))
        if not selected:
            raise UsageError("no dbt models matched --select")
        return [change_for_path(base, repo_relative(project.root / rel, root), root=root) for rel in selected]
    changes = list_sql_changes(base, cwd=root)
    if project is None:
        return changes
    filtered: list[SqlChange] = []
    for change in changes:
        candidate = root / change.path
        base_candidate = root / change.base_path
        if is_model_sql(candidate, project) or is_model_sql(base_candidate, project):
            filtered.append(change)
    return filtered


def sql_pair(
    options: SqlPairSource, cfg: Config, project: DbtProject | None
) -> tuple[str, str]:
    pairs = sql_pairs(options, cfg, project)
    if len(pairs) != 1:
        raise UsageError("this command currently expects a single model; pass a path or one --select")
    _, old_sql, new_sql = pairs[0]
    return old_sql, new_sql


def sql_pairs(
    options: SqlPairSource, cfg: Config, project: DbtProject | None
) -> list[tuple[str, str, str]]:
    """Return the head filename and both SQL versions for each selected model."""
    if options.old and options.new:
        return [
            (
                options.new,
                read_and_resolve(options.old, options, cfg, project),
                read_and_resolve(options.new, options, cfg, project),
            )
        ]
    if options.path and options.base:
        root = git_root()
        path = Path(options.path)
        rel = repo_relative(path if path.is_absolute() else root / path, root)
        change = change_for_path(options.base, rel, root=root)
        return [(change.path, *sql_for_change(change, options.base, root, options, cfg, project))]
    selectors = options.select
    if project is not None and selectors and options.base:
        root = git_root()
        pairs: list[tuple[str, str, str]] = []
        for rel in select_models(project, selectors, manifest=manifest_path(options, cfg)):
            change = change_for_path(options.base, repo_relative(project.root / rel, root), root=root)
            pairs.append((change.path, *sql_for_change(change, options.base, root, options, cfg, project)))
        if not pairs:
            raise UsageError("no dbt models matched --select")
        return pairs
    raise UsageError("this command requires --old and --new, a path plus --base, or --select plus --base")


def sql_for_change(
    change: SqlChange,
    base: str,
    root: Path,
    options: DbtSource,
    cfg: Config,
    project: DbtProject | None,
) -> tuple[str, str]:
    if change.status == "deleted":
        raise UsageError(f"{change.path} was deleted relative to {base}; nothing to emit")
    if change.status == "added":
        raise UsageError(f"{change.path} is new and has no version on {base}")
    new_path = root / change.path
    if not new_path.is_file():
        raise UsageError(f"SQL file not found: {change.path}")
    old_raw = git_show(base, change.base_path, cwd=root)
    new_raw = new_path.read_text(encoding="utf-8")
    if project is None or not should_resolve_dbt(new_path, project, options):
        return old_raw, new_raw
    return (
        resolve_base_sql(repo_relative(root / change.base_path, project.root), base, old_raw, options, cfg, project),
        resolve_head_sql(new_path, new_raw, options, cfg, project),
    )


def check_change(
    change: SqlChange,
    base: str,
    root: Path,
    adapter: Any,
    cfg: Config,
    options: CheckOptions,
    project: DbtProject | None,
) -> CheckResult:
    if change.status == "deleted":
        return CheckResult(
            verdict="changed",
            dialect=getattr(adapter, "dialect", "duckdb"),
            message=f"{change.path} was deleted relative to {base}",
            findings=[
                Finding(
                    code="deleted",
                    message="SQL file was deleted relative to the base ref",
                    severity="error",
                )
            ],
        )
    if change.status == "added":
        return CheckResult(
            verdict="unverified",
            dialect=getattr(adapter, "dialect", "duckdb"),
            message=f"{change.path} is new and has no version on {base}",
            findings=[
                Finding(
                    code="added",
                    message="SQL file is new; compare it with sameout query against a baseline file",
                    severity="error",
                )
            ],
        )
    old_sql, new_sql = sql_for_change(change, base, root, options, cfg, project)
    result = check_equivalence(old_sql, new_sql, adapter, cfg, analysis=options.command == "diff")
    if change.status == "renamed" and change.old_path:
        note = f"renamed from {change.old_path}"
        result = result.model_copy(
            update={"message": f"{result.message}; {note}" if result.message else note}
        )
    return result


def read_sql(path: str) -> str:
    file = Path(path)
    if not file.is_file():
        raise UsageError(f"SQL file not found: {path}")
    return file.read_text(encoding="utf-8")


def read_and_resolve(
    path: str, options: DbtSource, cfg: Config, project: DbtProject | None
) -> str:
    raw = read_sql(path)
    file = Path(path)
    if project is None or not should_resolve_dbt(file, project, options):
        return raw
    return resolve_head_sql(file, raw, options, cfg, project)


def should_resolve_dbt(path: Path, project: DbtProject, options: DbtSource) -> bool:
    if options.dbt or options.dbt_project or options.manifest:
        return True
    return is_model_sql(path if path.is_absolute() else project.root / path, project)


def resolve_head_sql(
    path: Path,
    raw: str,
    options: DbtSource,
    cfg: Config,
    project: DbtProject,
) -> str:
    resolved = resolve_model_sql(
        path,
        project=project,
        manifest=manifest_path(options, cfg),
        compile_if_needed=compile_flag(options, cfg),
        schema=cfg.dbt.schema_name,
        head_source=raw,
    )
    emit_warnings(resolved.warnings)
    return resolved.sql


def resolve_base_sql(
    model_rel: str,
    base: str,
    raw: str,
    options: DbtSource,
    cfg: Config,
    project: DbtProject,
) -> str:
    base_manifest = options.base_manifest or cfg.dbt.base_manifest
    if base_manifest:
        resolved = resolve_model_sql(
            model_rel,
            project=project,
            manifest=base_manifest,
            schema=cfg.dbt.schema_name,
            raw_sql=raw,
        )
        emit_warnings(resolved.warnings)
        return resolved.sql
    if compile_flag(options, cfg):
        resolved = compile_base_model(project=project, base=base, model_rel=model_rel)
        emit_warnings(resolved.warnings)
        return resolved.sql
    resolved = resolve_model_sql(
        model_rel,
        project=project,
        manifest=None,
        schema=cfg.dbt.schema_name,
        raw_sql=raw,
    )
    emit_warnings(resolved.warnings)
    return resolved.sql


def runtime_from_options(
    options: DbtSource,
    cfg: Config,
    project: DbtProject | None,
    *,
    adapter: str | None = None,
    dsn: str | None = None,
    db: str | None = None,
    dialect: str | None = None,
    require_connection: bool = True,
) -> RuntimeConnection:
    try:
        return resolve_runtime_connection(
            adapter=adapter,
            dsn=dsn,
            db=db,
            dialect=dialect,
            project=project,
            profile=options.profile or cfg.dbt.profile,
            target=options.target or cfg.dbt.target,
            profiles_dir=options.profiles_dir or cfg.dbt.profiles_dir,
            toml_snowflake=cfg.snowflake,
        )
    except UsageError:
        if require_connection:
            raise
        return RuntimeConnection(adapter="duckdb", dialect=dialect or "duckdb")


def open_runtime(runtime: RuntimeConnection, cfg: Config) -> Any:
    return open_adapter(
        runtime.db,
        timeout_s=cfg.effective_timeout_s,
        adapter=runtime.adapter,
        dsn=runtime.dsn,
        snowflake=cfg.snowflake,
        snowflake_profile=runtime.snowflake_profile,
    )


def emit_pair(old_sql: str, new_sql: str, dialect: str, cfg: Config) -> str:
    where = cfg.where
    sample = cfg.effective_sample
    sample_by = cfg.sample_by or cfg.key
    old_sql = apply_query_scope(old_sql, dialect=dialect, where=where, sample=sample, sample_by=sample_by)
    new_sql = apply_query_scope(new_sql, dialect=dialect, where=where, sample=sample, sample_by=sample_by)
    guard_sql(old_sql, dialect, allow_nondeterministic=cfg.allow_nondeterministic)
    guard_sql(new_sql, dialect, allow_nondeterministic=cfg.allow_nondeterministic)
    return compile_emit_sql(
        strip_sql(old_sql),
        strip_sql(new_sql),
        None,
        dialect=dialect,
        float_decimals=cfg.float_decimals,
        key=cfg.key,
        topk=cfg.topk,
    )
