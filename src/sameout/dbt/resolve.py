"""Native dbt model resolution for sameout checks, SQL emit, and fuzz."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from pydantic import ConfigDict, Field
from sqlglot import exp, parse_one
from sqlglot.errors import ParseError

from sameout.common.errors import UnverifiedError, UsageError
from sameout.common.model import FrozenModel
from sameout.schema.tables import ColumnSchema, TableSchema
from sameout.sqlgen.dialects import classify_type

_JINJA_LEFTOVER = re.compile(r"\{\{|\{%")
_REF = re.compile(
    r"\{\{\s*ref\(\s*['\"]([^'\"]+)['\"]\s*(?:,\s*['\"]([^'\"]+)['\"]\s*)?\)\s*\}\}"
)
_SOURCE = re.compile(
    r"\{\{\s*source\(\s*['\"]([^'\"]+)['\"]\s*,\s*['\"]([^'\"]+)['\"]\s*\)\s*\}\}"
)
_VAR = re.compile(
    r"\{\{\s*var\(\s*['\"]([^'\"]+)['\"]\s*(?:,\s*(.*?))?\s*\)\s*\}\}",
    re.DOTALL,
)
_QUOTED_VAR = re.compile(
    r"""(['"])\{\{\s*var\(\s*['"]([^'"]+)['"]\s*(?:,\s*(.*?))?\s*\)\s*\}\}\1""",
    re.DOTALL,
)
_CONFIG = re.compile(r"\{\{\s*config\s*\(", re.DOTALL)
_INCREMENTAL_IF = re.compile(
    r"\{%\s*if\s+(not\s+)?is_incremental\(\)\s*%\}(.*?)(?:\{%\s*else\s*%\}(.*?))?\{%\s*endif\s*%\}",
    re.DOTALL,
)


class DbtProject(FrozenModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    root: Path
    name: str
    model_paths: tuple[str, ...] = ("models",)
    target_path: str = "target"
    vars: dict[str, Any] = Field(default_factory=dict)
    schema_name: str | None = Field(default=None, alias="schema")
    profile: str | None = None


class ResolvedSql(FrozenModel):
    sql: str
    path: str
    mode: str
    warnings: list[str] = Field(default_factory=list)
    relation: str | None = None


def find_dbt_project(
    start: Path | None = None,
    *,
    explicit: str | Path | None = None,
) -> DbtProject | None:
    if explicit is not None:
        root = Path(explicit)
        project_file = root / "dbt_project.yml" if root.is_dir() else root
        if not project_file.is_file():
            raise UsageError(f"dbt project not found: {explicit}")
        return load_dbt_project(project_file.parent)
    cursor = (start or Path.cwd()).resolve()
    for candidate in [cursor, *cursor.parents]:
        project_file = candidate / "dbt_project.yml"
        if project_file.is_file():
            return load_dbt_project(candidate)
    return None


def load_dbt_project(root: Path) -> DbtProject:
    project_file = root / "dbt_project.yml"
    if not project_file.is_file():
        raise UsageError(f"dbt project not found: {root}")
    data = _load_yaml(project_file.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise UsageError(f"invalid dbt_project.yml in {root}")
    name = str(data.get("name") or root.name)
    model_paths = data.get("model-paths") or data.get("source-paths") or ["models"]
    if isinstance(model_paths, str):
        model_paths = [model_paths]
    target_path = str(data.get("target-path") or "target")
    profile = data.get("profile")
    profile_name = str(profile) if isinstance(profile, str) and profile else None
    vars_section = data.get("vars") if isinstance(data.get("vars"), dict) else {}
    project_vars: dict[str, Any] = {}
    if isinstance(vars_section, dict):
        nested = vars_section.get(name)
        if isinstance(nested, dict):
            project_vars.update(nested)
        for key, value in vars_section.items():
            if key != name and not isinstance(value, dict):
                project_vars[key] = value
    return DbtProject(
        root=root,
        name=name,
        model_paths=tuple(str(item) for item in model_paths),
        target_path=target_path,
        vars=project_vars,
        profile=profile_name,
    )


def is_model_sql(path: Path, project: DbtProject) -> bool:
    try:
        rel = path.resolve().relative_to(project.root.resolve())
    except ValueError:
        rel = Path(path)
    parts = Path(rel).as_posix().split("/")
    if not parts or not parts[-1].endswith(".sql"):
        return False
    model_roots = {item.strip("/").split("/")[0] for item in project.model_paths}
    return parts[0] in model_roots


def list_model_sql(project: DbtProject) -> list[str]:
    found: list[str] = []
    for model_path in project.model_paths:
        root = project.root / model_path
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*.sql")):
            found.append(path.resolve().relative_to(project.root.resolve()).as_posix())
    return found


def default_manifest(project: DbtProject) -> Path:
    return project.root / project.target_path / "manifest.json"


def resolve_model_sql(
    path: str | Path,
    *,
    project: DbtProject,
    manifest: str | Path | None = None,
    compile_if_needed: bool = False,
    schema: str | None = None,
    raw_sql: str | None = None,
    head_source: str | None = None,
) -> ResolvedSql:
    model_path = Path(path)
    if not model_path.is_absolute():
        model_path = (project.root / model_path).resolve()
    rel = _rel_to_project(model_path, project)
    manifest_path = Path(manifest) if manifest else default_manifest(project)
    # Baselines may only use an explicit baseline manifest. For a comparison,
    # verify the current source before using any cached compilation.
    use_compiled = raw_sql is None or manifest is not None
    node = _manifest_node(manifest_path, rel, project) if use_compiled and manifest_path.is_file() else None
    if head_source is not None:
        cached = node.get("raw_code", node.get("raw_sql")) if node else None
        if not isinstance(cached, str) or cached.strip() != head_source.strip():
            node = None
    if compile_if_needed and raw_sql is None and not (node and (node.get("compiled_code") or node.get("compiled_sql"))):
        compile_dbt(project)
        manifest_path = default_manifest(project)
        node = _manifest_node(manifest_path, rel, project) if manifest_path.is_file() else None
    if node is not None:
        compiled = node.get("compiled_code") or node.get("compiled_sql")
        if isinstance(compiled, str) and compiled.strip():
            return ResolvedSql(
                sql=compiled if compiled.endswith("\n") else compiled + "\n",
                path=rel,
                mode="manifest",
                relation=_relation_name(node, schema or project.schema_name),
            )
        compiled_path = node.get("compiled_path")
        if raw_sql is None and head_source is None and isinstance(compiled_path, str):
            compiled_file = _compiled_file(project, compiled_path)
            if compiled_file is not None:
                return ResolvedSql(
                    sql=compiled_file.read_text(encoding="utf-8"),
                    path=rel,
                    mode="compiled",
                    relation=_relation_name(node, schema or project.schema_name),
                )
    if raw_sql is None and head_source is None:
        compiled_guess = _guess_compiled_path(project, rel)
        if compiled_guess is not None:
            return ResolvedSql(
                sql=compiled_guess.read_text(encoding="utf-8"),
                path=rel,
                mode="compiled",
                relation=model_path.stem,
            )
    source = raw_sql if raw_sql is not None else head_source
    if source is None:
        source = _read_model(model_path, rel)
    rendered, warnings = preprocess_dbt_sql(
        source,
        project=project,
        manifest_path=manifest_path if manifest_path.is_file() else None,
        schema=schema or project.schema_name,
        model_name=model_path.stem,
    )
    if _JINJA_LEFTOVER.search(rendered):
        warnings.append(
            f"{rel} still contains Jinja after lightweight preprocessing; "
            "run with --manifest or --dbt-compile"
        )
        raise UsageError(warnings[-1])
    return ResolvedSql(sql=rendered, path=rel, mode="fallback", warnings=warnings)


def preprocess_dbt_sql(
    sql: str,
    *,
    project: DbtProject,
    manifest_path: Path | None = None,
    schema: str | None = None,
    model_name: str | None = None,
) -> tuple[str, list[str]]:
    warnings: list[str] = []
    text = _strip_config(sql)
    text = _resolve_incremental(text)
    manifest = _load_manifest(manifest_path) if manifest_path and manifest_path.is_file() else None

    def replace_ref(match: re.Match[str]) -> str:
        first, second = match.group(1), match.group(2)
        model = second or first
        return _resolve_ref(model, manifest=manifest, schema=schema)

    def replace_source(match: re.Match[str]) -> str:
        source_name, table = match.group(1), match.group(2)
        return _resolve_source(source_name, table, manifest=manifest)

    def resolve_var(key: str, default: str | None) -> Any:
        if key in project.vars:
            return project.vars[key]
        if default is not None and default.strip():
            rendered = _render_var_default(default.strip())
            if rendered.startswith("'") and rendered.endswith("'"):
                return rendered[1:-1].replace("''", "'")
            return rendered
        raise UnverifiedError(
            f"dbt var({key!r}) has no value or default. Set it in dbt_project.yml or compile the model."
        )

    def replace_quoted_var(match: re.Match[str]) -> str:
        quote = match.group(1)
        value = resolve_var(match.group(2), match.group(3))
        if value is None:
            return "NULL"
        text_value = str(value).replace(quote, quote + quote)
        return f"{quote}{text_value}{quote}"

    def replace_var(match: re.Match[str]) -> str:
        value = resolve_var(match.group(1), match.group(2))
        if value is None:
            return "NULL"
        return _sql_literal(value)

    text = _REF.sub(replace_ref, text)
    text = _SOURCE.sub(replace_source, text)
    text = _QUOTED_VAR.sub(replace_quoted_var, text)
    text = _VAR.sub(replace_var, text)
    if model_name:
        text = re.sub(r"\{\{\s*this\s*\}\}", _qualify(schema, model_name), text)
    if _JINJA_LEFTOVER.search(text):
        warnings.append(
            "custom Jinja remains after lightweight dbt preprocessing; "
            "use --manifest or --dbt-compile for a full compile"
        )
    return text.strip() + "\n", warnings


def compile_dbt(project: DbtProject, *, cwd: Path | None = None) -> None:
    dbt = shutil.which("dbt")
    if dbt is None:
        raise UsageError("--dbt-compile requires the dbt CLI on PATH")
    proc = subprocess.run(
        [dbt, "compile"],
        cwd=cwd or project.root,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        raise UsageError(f"dbt compile failed: {err}")


def compile_base_model(
    *,
    project: DbtProject,
    base: str,
    model_rel: str,
) -> ResolvedSql:
    from sameout.git.repo import validate_git_ref

    ref = validate_git_ref(base)
    tmp = Path(tempfile.mkdtemp(prefix="sameout-dbt-"))
    worktree = tmp / "worktree"
    git_cwd = _git_cwd(project.root)
    try:
        subprocess.run(
            ["git", "worktree", "add", "--detach", str(worktree), ref],
            cwd=git_cwd,
            check=True,
            capture_output=True,
            text=True,
        )
        base_root = worktree / project.root.resolve().relative_to(git_cwd.resolve())
        if not (base_root / "dbt_project.yml").is_file():
            base_root = worktree
        base_project = load_dbt_project(base_root)
        compile_dbt(base_project, cwd=base_root)
        return resolve_model_sql(model_rel, project=base_project, compile_if_needed=False)
    except subprocess.CalledProcessError as exc:
        err = (exc.stderr or "").strip()
        raise UsageError(f"cannot create temporary git worktree for {ref}: {err}") from exc
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(worktree)],
            cwd=git_cwd,
            capture_output=True,
            text=True,
        )
        shutil.rmtree(tmp, ignore_errors=True)


def load_dbt_schema(
    project: DbtProject,
    *,
    manifest: str | Path | None = None,
) -> dict[str, TableSchema]:
    tables: dict[str, TableSchema] = {}
    manifest_path = Path(manifest) if manifest else default_manifest(project)
    if manifest_path.is_file():
        tables.update(_tables_from_manifest(manifest_path))
    for schema_file in _schema_files(project):
        for key, table in _tables_from_schema_yml(schema_file).items():
            tables[key] = _merge_table(tables.get(key), table)
    if not tables:
        raise UsageError(
            f"no dbt schema.yml or manifest columns found in {project.root}; pass --schema DDL"
        )
    return tables


def rewrite_sql_for_fuzz(sql: str, tables: dict[str, TableSchema]) -> str:
    known = {name.lower() for name in tables}
    known.update(table.name.lower() for table in tables.values())
    try:
        tree = parse_one(sql, read="duckdb")
    except ParseError:
        return sql
    for table in tree.find_all(exp.Table):
        if table.name and table.name.lower() in known:
            table.set("db", None)
            table.set("catalog", None)
    return tree.sql(dialect="duckdb")


def emit_warnings(warnings: list[str]) -> None:
    for warning in warnings:
        sys.stderr.write(f"warning: {warning}\n")


def parse_simple_yaml(text: str) -> Any:
    return _parse_simple_yaml(text)


def load_yaml_mapping(path: Path) -> dict[str, Any]:
    data = _load_yaml(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise UsageError(f"invalid YAML mapping in {path}")
    return data


_CONFIG_TAGS = re.compile(
    r"""tags\s*=\s*\[(.*?)\]""",
    re.DOTALL,
)
_TAG_ITEM = re.compile(r"""['"]([^'"]+)['"]""")


def parse_selectors(values: list[str] | None) -> list[list[str]]:
    groups: list[list[str]] = []
    for value in values or []:
        for chunk in re.split(r"\s+", value.strip()):
            if not chunk:
                continue
            parts = [part.strip() for part in chunk.split(",") if part.strip()]
            if parts:
                groups.append(parts)
    return groups


def model_tags(
    project: DbtProject,
    rel_path: str,
    *,
    manifest: str | Path | None = None,
) -> set[str]:
    tags: set[str] = set()
    manifest_path = Path(manifest) if manifest else default_manifest(project)
    if manifest_path.is_file():
        node = _manifest_node(manifest_path, rel_path, project)
        if node is not None:
            tags.update(_tags_from_node(node))
    model_path = project.root / rel_path
    if model_path.is_file():
        tags.update(_tags_from_sql(model_path.read_text(encoding="utf-8")))
    return tags


def select_models(
    project: DbtProject,
    selectors: list[str] | None,
    *,
    manifest: str | Path | None = None,
    candidates: list[str] | None = None,
) -> list[str]:
    models = candidates if candidates is not None else list_model_sql(project)
    groups = parse_selectors(selectors)
    if not groups:
        return models
    selected: list[str] = []
    for path in models:
        name = Path(path).stem
        tags = model_tags(project, path, manifest=manifest)
        if any(all(_selector_matches(path, name, tags, item) for item in group) for group in groups):
            selected.append(path)
    return selected


def _selector_matches(path: str, name: str, tags: set[str], selector: str) -> bool:
    if selector.startswith("path:"):
        prefix = selector[5:].strip().rstrip("/")
        return path == prefix or path.startswith(prefix + "/")
    if selector.startswith("tag:"):
        return selector[4:] in tags
    wanted = selector[:-4] if selector.endswith(".sql") else selector
    return wanted in {name, path, Path(path).name, Path(path).stem}


def _tags_from_node(node: dict[str, Any]) -> set[str]:
    tags: set[str] = set()
    raw = node.get("tags")
    if isinstance(raw, list):
        tags.update(str(item) for item in raw)
    config = node.get("config")
    if isinstance(config, dict) and isinstance(config.get("tags"), list):
        tags.update(str(item) for item in config["tags"])
    return tags


def _tags_from_sql(sql: str) -> set[str]:
    tags: set[str] = set()
    for match in _CONFIG_TAGS.finditer(sql):
        tags.update(_TAG_ITEM.findall(match.group(1)))
    return tags


def _read_model(path: Path, rel: str) -> str:
    if not path.is_file():
        raise UsageError(f"SQL file not found: {rel}")
    return path.read_text(encoding="utf-8")


def _git_cwd(start: Path) -> Path:
    cursor = start.resolve()
    for candidate in [cursor, *cursor.parents]:
        if (candidate / ".git").exists():
            return candidate
    return cursor


def _rel_to_project(path: Path, project: DbtProject) -> str:
    try:
        return path.resolve().relative_to(project.root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _manifest_node(manifest_path: Path, rel: str, project: DbtProject) -> dict[str, Any] | None:
    data = _load_manifest(manifest_path)
    nodes = data.get("nodes")
    if not isinstance(nodes, dict):
        return None
    wanted = rel.replace("\\", "/")
    stem = Path(rel).stem
    for node in nodes.values():
        if not isinstance(node, dict) or node.get("resource_type") != "model":
            continue
        original = str(node.get("original_file_path") or node.get("path") or "").replace("\\", "/")
        if original == wanted or original.endswith("/" + wanted) or node.get("name") == stem:
            return node
    _ = project
    return None


def _compiled_file(project: DbtProject, compiled_path: str) -> Path | None:
    candidates = [
        project.root / compiled_path,
        project.root / project.target_path / compiled_path,
        Path(compiled_path),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _guess_compiled_path(project: DbtProject, rel: str) -> Path | None:
    compiled_root = project.root / project.target_path / "compiled"
    if not compiled_root.is_dir():
        return None
    direct = compiled_root / project.name / rel
    if direct.is_file():
        return direct
    matches = list(compiled_root.glob(f"**/{Path(rel).name}"))
    for match in matches:
        if match.as_posix().endswith(rel):
            return match
    return matches[0] if len(matches) == 1 else None


def _relation_name(node: dict[str, Any], schema: str | None) -> str:
    alias = str(node.get("alias") or node.get("name") or "model")
    node_schema = node.get("schema") or schema
    database = node.get("database")
    parts = [str(part) for part in (database, node_schema, alias) if part]
    return ".".join(parts) if parts else alias


def _resolve_ref(model: str, *, manifest: dict[str, Any] | None, schema: str | None) -> str:
    if manifest:
        nodes = manifest.get("nodes")
        if isinstance(nodes, dict):
            for node in nodes.values():
                if (
                    isinstance(node, dict)
                    and node.get("resource_type") == "model"
                    and node.get("name") == model
                ):
                    return _relation_name(node, schema)
    return _qualify(schema, model)


def _resolve_source(source_name: str, table: str, *, manifest: dict[str, Any] | None) -> str:
    if manifest:
        sources = manifest.get("sources")
        if isinstance(sources, dict):
            for node in sources.values():
                if not isinstance(node, dict):
                    continue
                if node.get("source_name") == source_name and node.get("name") == table:
                    schema = node.get("schema") or source_name
                    ident = node.get("identifier") or table
                    database = node.get("database")
                    parts = [str(part) for part in (database, schema, ident) if part]
                    return ".".join(parts)
    return f"{source_name}.{table}"


def _qualify(schema: str | None, name: str) -> str:
    return f"{schema}.{name}" if schema else name


def _strip_config(sql: str) -> str:
    out: list[str] = []
    i = 0
    while True:
        match = _CONFIG.search(sql, i)
        if match is None:
            out.append(sql[i:])
            break
        out.append(sql[i : match.start()])
        i = _matching_jinja_call(sql, match.end() - 1)
    return "".join(out)


def _matching_jinja_call(sql: str, open_paren: int) -> int:
    depth = 0
    i = open_paren
    while i < len(sql):
        ch = sql[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                close = sql.find("}}", i)
                return len(sql) if close < 0 else close + 2
        i += 1
    return len(sql)


def _resolve_incremental(sql: str) -> str:
    def repl(match: re.Match[str]) -> str:
        negated = bool(match.group(1))
        body = match.group(2) or ""
        otherwise = match.group(3) or ""
        if negated:
            return body
        return otherwise

    return _INCREMENTAL_IF.sub(repl, sql)


def _render_var_default(raw: str) -> str:
    text = raw.strip()
    if (text.startswith("'") and text.endswith("'")) or (text.startswith('"') and text.endswith('"')):
        return "'" + text[1:-1].replace("'", "''") + "'"
    return text


def _sql_literal(value: Any) -> str:
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def _load_manifest(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise UsageError(f"cannot read dbt manifest {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise UsageError(f"invalid dbt manifest {path}")
    return data


def _schema_files(project: DbtProject) -> list[Path]:
    files: list[Path] = []
    for model_path in project.model_paths:
        root = project.root / model_path
        if root.is_dir():
            files.extend(sorted(root.rglob("*.yml")))
            files.extend(sorted(root.rglob("*.yaml")))
    return files


def _tables_from_schema_yml(path: Path) -> dict[str, TableSchema]:
    data = _load_yaml(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return {}
    tables: dict[str, TableSchema] = {}
    for section in ("models", "sources", "seeds"):
        items = data.get(section)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            if section == "sources":
                source_name = str(item.get("name") or "source")
                nested = item.get("tables")
                if not isinstance(nested, list):
                    continue
                for table in nested:
                    if isinstance(table, dict) and table.get("name"):
                        parsed = _table_from_columns(str(table["name"]), table.get("columns"))
                        if parsed is not None:
                            tables[parsed.name.lower()] = parsed
                            tables[f"{source_name}.{parsed.name}".lower()] = parsed
                continue
            name = item.get("name")
            if not name:
                continue
            parsed = _table_from_columns(str(name), item.get("columns"))
            if parsed is not None:
                tables[parsed.name.lower()] = parsed
    return tables


def _tables_from_manifest(path: Path) -> dict[str, TableSchema]:
    data = _load_manifest(path)
    tables: dict[str, TableSchema] = {}
    for collection in ("nodes", "sources"):
        items = data.get(collection)
        if not isinstance(items, dict):
            continue
        for node in items.values():
            if not isinstance(node, dict):
                continue
            name = str(node.get("alias") or node.get("name") or "")
            parsed = _table_from_columns(name, _manifest_columns(node.get("columns")))
            if parsed is not None:
                tables[parsed.name.lower()] = parsed
    return tables


def _manifest_columns(columns: Any) -> list[dict[str, Any]]:
    if not isinstance(columns, dict):
        return []
    out: list[dict[str, Any]] = []
    for name, meta in columns.items():
        item: dict[str, Any] = {"name": name}
        if isinstance(meta, dict):
            item.update(meta)
        out.append(item)
    return out


def _merge_table(existing: TableSchema | None, incoming: TableSchema) -> TableSchema:
    if existing is None:
        return incoming
    by_name = {col.name.lower(): col for col in existing.columns}
    merged: list[ColumnSchema] = []
    seen: set[str] = set()
    for col in incoming.columns:
        prev = by_name.get(col.name.lower())
        if prev is None:
            merged.append(col)
        else:
            merged.append(
                ColumnSchema(
                    name=col.name,
                    sql_type=col.sql_type or prev.sql_type,
                    kind=col.kind if col.kind != "other" else prev.kind,
                    not_null=col.not_null or prev.not_null,
                    unique=col.unique or prev.unique,
                    accepted_values=col.accepted_values or prev.accepted_values,
                )
            )
        seen.add(col.name.lower())
    for col in existing.columns:
        if col.name.lower() not in seen:
            merged.append(col)
    return TableSchema(name=incoming.name or existing.name, columns=tuple(merged))


def _table_from_columns(name: str, columns: Any) -> TableSchema | None:
    if not name or not isinstance(columns, list) or not columns:
        return None
    parsed: list[ColumnSchema] = []
    for column in columns:
        if not isinstance(column, dict) or not column.get("name"):
            continue
        sql_type = str(column.get("data_type") or column.get("dataType") or "VARCHAR")
        tests = column.get("tests") or column.get("data_tests") or []
        not_null = False
        unique = False
        accepted: list[Any] = []
        constraints = column.get("constraints")
        if isinstance(constraints, list):
            for constraint in constraints:
                if isinstance(constraint, dict) and constraint.get("type") == "not_null":
                    not_null = True
                if isinstance(constraint, dict) and constraint.get("type") == "unique":
                    unique = True
        if isinstance(tests, list):
            for test in tests:
                if test == "not_null":
                    not_null = True
                    continue
                if test == "unique":
                    unique = True
                    continue
                if isinstance(test, dict) and "accepted_values" in test:
                    spec = test["accepted_values"]
                    values = spec.get("values") if isinstance(spec, dict) else spec
                    if isinstance(values, list):
                        accepted.extend(values)
                if isinstance(test, dict) and "not_null" in test:
                    not_null = True
                if isinstance(test, dict) and "unique" in test:
                    unique = True
        parsed.append(
            ColumnSchema(
                name=str(column["name"]),
                sql_type=sql_type,
                kind=classify_type(sql_type),
                not_null=not_null,
                unique=unique,
                accepted_values=tuple(accepted),
            )
        )
    if not parsed:
        return None
    return TableSchema(name=name, columns=tuple(parsed))


def _load_yaml(text: str) -> Any:
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        return _parse_simple_yaml(text)
    loaded = yaml.safe_load(text)
    return loaded if loaded is not None else {}


def _parse_simple_yaml(text: str) -> Any:
    lines = _yaml_lines(text)
    if not lines:
        return {}
    value, index = _yaml_block(lines, 0, lines[0][0])
    if index != len(lines):
        raise UsageError("unsupported YAML structure in dbt file")
    return value


def _yaml_lines(text: str) -> list[tuple[int, str]]:
    lines: list[tuple[int, str]] = []
    for raw in text.splitlines():
        stripped = _strip_yaml_comment(raw).rstrip()
        if not stripped.strip():
            continue
        indent = len(stripped) - len(stripped.lstrip(" "))
        lines.append((indent, stripped.lstrip(" ")))
    return lines


def _strip_yaml_comment(line: str) -> str:
    out: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(line):
        ch = line[i]
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in {"'", '"'}:
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "#":
            break
        out.append(ch)
        i += 1
    return "".join(out)


def _yaml_block(lines: list[tuple[int, str]], index: int, indent: int) -> tuple[Any, int]:
    if index >= len(lines):
        return {}, index
    _, content = lines[index]
    if content.startswith("- "):
        return _yaml_list(lines, index, indent)
    return _yaml_map(lines, index, indent)


def _yaml_list(lines: list[tuple[int, str]], index: int, indent: int) -> tuple[list[Any], int]:
    items: list[Any] = []
    while index < len(lines):
        line_indent, content = lines[index]
        if line_indent < indent or not content.startswith("- "):
            break
        if line_indent > indent:
            break
        rest = content[2:].strip()
        index += 1
        if not rest:
            nested, index = _yaml_nested(lines, index, line_indent)
            items.append({} if nested is None else nested)
            continue
        if rest.endswith(":") and rest.count(":") == 1:
            key = rest[:-1].strip()
            nested, index = _yaml_nested(lines, index, line_indent)
            items.append({key: {} if nested is None else nested})
            continue
        if ":" in rest and not rest.startswith("{") and not _looks_like_scalar(rest):
            key, _, raw_val = rest.partition(":")
            item: dict[str, Any] = {}
            if raw_val.strip():
                item[key.strip()] = _yaml_scalar(raw_val.strip())
            else:
                nested, index = _yaml_nested(lines, index, line_indent)
                item[key.strip()] = {} if nested is None else nested
            extra, index = _yaml_continuation_map(lines, index, line_indent)
            item.update(extra)
            items.append(item)
            continue
        items.append(_yaml_scalar(rest))
    return items, index


def _yaml_map(lines: list[tuple[int, str]], index: int, indent: int) -> tuple[dict[str, Any], int]:
    mapping: dict[str, Any] = {}
    while index < len(lines):
        line_indent, content = lines[index]
        if line_indent < indent or content.startswith("- "):
            break
        if line_indent > indent:
            break
        if ":" not in content:
            raise UsageError(f"unsupported YAML line: {content}")
        key, _, raw_val = content.partition(":")
        index += 1
        if raw_val.strip():
            mapping[key.strip()] = _yaml_scalar(raw_val.strip())
            continue
        nested, index = _yaml_nested(lines, index, line_indent)
        mapping[key.strip()] = {} if nested is None else nested
    return mapping, index


def _yaml_nested(
    lines: list[tuple[int, str]], index: int, parent_indent: int
) -> tuple[Any, int]:
    if index >= len(lines):
        return None, index
    next_indent, _ = lines[index]
    if next_indent <= parent_indent:
        return None, index
    return _yaml_block(lines, index, next_indent)


def _yaml_continuation_map(
    lines: list[tuple[int, str]], index: int, item_indent: int
) -> tuple[dict[str, Any], int]:
    if index >= len(lines):
        return {}, index
    next_indent, content = lines[index]
    if next_indent <= item_indent or content.startswith("- "):
        return {}, index
    nested, index = _yaml_map(lines, index, next_indent)
    return nested, index


def _looks_like_scalar(text: str) -> bool:
    return (text.startswith("'") and text.endswith("'")) or (
        text.startswith('"') and text.endswith('"')
    )


def _yaml_scalar(value: str) -> Any:
    text = value.strip()
    if text in {"true", "True"}:
        return True
    if text in {"false", "False"}:
        return False
    if text in {"null", "Null", "~"}:
        return None
    if (text.startswith("'") and text.endswith("'")) or (text.startswith('"') and text.endswith('"')):
        return text[1:-1]
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [_yaml_scalar(part.strip()) for part in _split_flow(inner)]
    try:
        if "." in text:
            return float(text)
        return int(text)
    except ValueError:
        return text


def _split_flow(inner: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    quote: str | None = None
    for ch in inner:
        if quote:
            current.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in {"'", '"'}:
            quote = ch
            current.append(ch)
            continue
        if ch == ",":
            parts.append("".join(current).strip())
            current = []
            continue
        current.append(ch)
    if current:
        parts.append("".join(current).strip())
    return parts
