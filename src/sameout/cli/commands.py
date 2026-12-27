"""CLI command handlers. Each handler receives validated options."""

from __future__ import annotations

import sys
from contextlib import ExitStack
from pathlib import Path

from sameout.cli.options import (
    CheckOptions,
    DbtListOptions,
    DbtResolveOptions,
    FuzzOptions,
    InitOptions,
    QueryOptions,
    SqlOptions,
)
from sameout.cli.output import emit_results
from sameout.cli.resolve import (
    check_change,
    check_changes,
    config_from_options,
    dbt_project,
    emit_pair,
    manifest_path,
    open_runtime,
    read_and_resolve,
    runtime_from_options,
    sql_for_change,
    sql_pair,
    sql_pairs,
)
from sameout.common.canonical import dumps
from sameout.common.errors import UnverifiedError, UsageError
from sameout.config.settings import DEFAULT_CONFIG_NAME, Config, starter_toml
from sameout.dbt.resolve import emit_warnings, load_dbt_schema, resolve_model_sql, rewrite_sql_for_fuzz, select_models
from sameout.engine.check import check_equivalence
from sameout.engine.models import EXIT_OK, CheckResult
from sameout.fuzz.search import format_fuzz_text, fuzz_equivalence
from sameout.git.repo import git_root
from sameout.sqlgen.dialects import normalize_dialect


def _compare_cfg(cfg: Config, path: str, options: CheckOptions | QueryOptions) -> Config:
    raw_exclude = getattr(options, "exclude_columns", None)
    exclude = list(raw_exclude) if raw_exclude else None
    return cfg.for_model(
        path,
        key=options.key,
        mode=options.mode,
        where=options.where,
        sample=options.sample,
        sample_by=options.sample_by,
        exclude_columns=exclude,
        timeout_s=options.timeout,
    )


def cmd_check(options: CheckOptions) -> int:
    root = git_root()
    cfg = config_from_options(options, search_from=root)
    project = dbt_project(options, cfg, search_from=root)
    changes = check_changes(options.path, options.base, root, project, options, cfg)
    if not changes:
        message = f"no changed .sql files against {options.base}"
        if options.format == "json":
            sys.stdout.write(dumps({"checks": [], "message": message, "verdict": "identical"}))
        elif options.format == "markdown":
            sys.stdout.write(f"## sameout\n\n**Verdict:** `identical`\n\n{message}\n")
        else:
            sys.stdout.write(f"verdict: identical\nmessage: {message}\n")
        return EXIT_OK
    runtime = runtime_from_options(
        options,
        cfg,
        project,
        adapter=options.adapter,
        dsn=options.dsn,
        db=options.db,
        dialect=options.dialect,
    )
    if options.emit_sql:
        dialect = normalize_dialect(options.dialect or runtime.dialect)
        chunks = []
        for change in changes:
            model_cfg = _compare_cfg(cfg, change.path, options)
            old_sql, new_sql = sql_for_change(change, options.base, root, options, cfg, project)
            chunks.append(emit_pair(old_sql, new_sql, dialect, model_cfg))
        sys.stdout.write("\n".join(chunks))
        return EXIT_OK
    model_configs = {change.path: _compare_cfg(cfg, change.path, options) for change in changes}
    with ExitStack() as stack:
        adapters = {}
        results: list[tuple[str, CheckResult]] = []
        for change in changes:
            model_cfg = model_configs[change.path]
            timeout = model_cfg.effective_timeout_s
            if timeout not in adapters:
                adapter = open_runtime(runtime, model_cfg)
                stack.callback(adapter.close)
                adapters[timeout] = adapter
            adapter = adapters[timeout]
            try:
                result = check_change(change, options.base, root, adapter, model_cfg, options, project)
            except UnverifiedError as exc:
                if options.command != "diff":
                    raise
                result = CheckResult(verdict="unverified", dialect=adapter.dialect, message=str(exc))
            results.append((change.path, result))
    return emit_results(
        results,
        options.format,
        analysis=options.command == "diff",
        model_configs=model_configs,
        verbose=options.verbose,
    )


def cmd_query(options: QueryOptions) -> int:
    cfg = _compare_cfg(config_from_options(options), options.new, options)
    project = dbt_project(options, cfg, search_from=Path.cwd())
    old_sql = read_and_resolve(options.old, options, cfg, project)
    new_sql = read_and_resolve(options.new, options, cfg, project)
    runtime = runtime_from_options(
        options,
        cfg,
        project,
        adapter=options.adapter,
        dsn=options.dsn,
        db=options.db,
        dialect=options.dialect,
    )
    if options.emit_sql:
        dialect = normalize_dialect(options.dialect or runtime.dialect)
        sys.stdout.write(emit_pair(old_sql, new_sql, dialect, cfg))
        return EXIT_OK
    adapter = open_runtime(runtime, cfg)
    try:
        result = check_equivalence(old_sql, new_sql, adapter, cfg)
    finally:
        adapter.close()
    return emit_results([("query", result)], options.format, cfg=cfg, verbose=options.verbose)


def cmd_fuzz(options: FuzzOptions) -> int:
    cfg = config_from_options(options)
    project = dbt_project(options, cfg, search_from=Path.cwd())
    old_sql, new_sql = sql_pair(options, cfg, project)
    schema = None
    schema_path = options.schema_path
    db = options.db
    if project is not None and not schema_path:
        try:
            schema = load_dbt_schema(project, manifest=manifest_path(options, cfg))
        except UsageError:
            if not db:
                raise
    if schema is not None:
        old_sql = rewrite_sql_for_fuzz(old_sql, schema)
        new_sql = rewrite_sql_for_fuzz(new_sql, schema)
    if schema is None and not schema_path and not db:
        raise UsageError("sameout fuzz requires --schema, --db, or a dbt schema.yml/manifest")
    result = fuzz_equivalence(
        old_sql,
        new_sql,
        schema_path=schema_path,
        db=db,
        schema=schema,
        max_examples=options.max_examples,
        seed=options.seed,
        timeout_s=cfg.effective_timeout_s,
        allow_nondeterministic=cfg.allow_nondeterministic,
    )
    if options.format == "json":
        sys.stdout.write(dumps(result.to_dict()))
    else:
        sys.stdout.write(format_fuzz_text(result))
    return result.exit_code


def cmd_sql(options: SqlOptions) -> int:
    cfg = config_from_options(options)
    project = dbt_project(options, cfg, search_from=Path.cwd())
    runtime = runtime_from_options(
        options,
        cfg,
        project,
        dialect=options.dialect,
        require_connection=False,
    )
    dialect = normalize_dialect(options.dialect or runtime.dialect)
    pairs = sql_pairs(options, cfg, project)
    chunks = [
        emit_pair(old_sql, new_sql, dialect, cfg.for_model(path, key=options.key))
        for path, old_sql, new_sql in pairs
    ]
    sys.stdout.write("\n".join(chunks))
    return EXIT_OK


def cmd_init(options: InitOptions) -> int:
    target = Path(DEFAULT_CONFIG_NAME)
    if target.is_file() and not options.force:
        raise UsageError(f"{DEFAULT_CONFIG_NAME} already exists; pass --force to overwrite")
    dbt = (Path.cwd() / "dbt_project.yml").is_file()
    target.write_text(starter_toml(dbt=dbt), encoding="utf-8")
    sys.stdout.write(f"wrote {target}\n")
    return EXIT_OK


def cmd_dbt(options: DbtListOptions | DbtResolveOptions) -> int:
    cfg = config_from_options(options)
    project = dbt_project(options, cfg, search_from=Path.cwd(), required=True)
    if project is None:
        raise UsageError("dbt project not found; pass --dbt-project or run inside a dbt repo")
    selected = select_models(
        project,
        options.select,
        manifest=manifest_path(options, cfg),
    )
    if isinstance(options, DbtListOptions):
        for path in selected:
            sys.stdout.write(path + "\n")
        return EXIT_OK
    paths = [options.path] if options.path else (selected if options.select else [])
    if not paths:
        raise UsageError("sameout dbt resolve requires a model path or --select")
    for path in paths:
        resolved = resolve_model_sql(
            path,
            project=project,
            manifest=manifest_path(options, cfg),
            compile_if_needed=bool(options.dbt_compile or cfg.dbt.compile),
            schema=cfg.dbt.schema_name,
        )
        emit_warnings(resolved.warnings)
        sys.stdout.write(resolved.sql if resolved.sql.endswith("\n") else resolved.sql + "\n")
    return EXIT_OK
