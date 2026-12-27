"""CLI result formatting and error output."""

from __future__ import annotations

import os
import sys
from typing import Any

from sameout.common.canonical import dumps
from sameout.config.settings import Config
from sameout.engine.models import EXIT_CHANGED, EXIT_OK, CheckResult
from sameout.engine.plain import format_plain, format_plain_markdown
from sameout.engine.report import format_aggregates, format_markdown, format_text
from sameout.sqlgen.compile import compile_stage1, compile_stage2
from sameout.sqlgen.dialects import classify_type


def emit_results(
    results: list[tuple[str, CheckResult]],
    fmt: str,
    *,
    analysis: bool = False,
    cfg: Config | None = None,
    model_configs: dict[str, Config] | None = None,
    verbose: bool = False,
) -> int:
    """Keep the observed verdict in diff reports, even when changes are intentional."""
    multiple = len(results) > 1
    items: list[dict[str, Any]] = []
    sections: list[str] = []
    order = {
        "identical": 0,
        "equivalent": 1,
        "inconclusive": 2,
        "changed": 3,
        "drifted": 3,
        "unverified": 4,
    }
    worst = max((result for _, result in results), key=lambda result: order[result.verdict])
    for name, result in results:
        if analysis and result.verdict != "unverified":
            notes = [f.model_copy(update={"severity": "info"}) for f in result.findings]
            result = result.model_copy(update={"findings": notes})
        if fmt == "json":
            item = result.to_dict()
            if multiple or analysis:
                item["path"] = name
            items.append(item)
            continue
        if model_configs is not None:
            cfg = model_configs[name]
        use_plain = cfg is not None and not analysis
        if fmt == "markdown":
            section = (
                format_plain_markdown(result, cfg, title=name, verbose=verbose)
                if use_plain and cfg is not None
                else format_markdown(result, title=name)
            )
        else:
            if use_plain and cfg is not None:
                section = format_plain(result, cfg, title=name, verbose=verbose)
            else:
                title = f"## {name}\n" if multiple or analysis else ""
                section = title + format_text(result)
        if analysis:
            section += format_aggregates(result.columns, markdown=fmt == "markdown")
        sections.append(section)

    if fmt == "json":
        sys.stdout.write(dumps({"checks": items, "verdict": worst.verdict} if multiple else items[0]))
    else:
        sys.stdout.write("\n".join(sections))
    return EXIT_OK if analysis and worst.exit_code == EXIT_CHANGED else worst.exit_code


def write_error(message: str) -> None:
    sys.stderr.write(redact_cli(message).rstrip() + "\n")


def redact_cli(message: str) -> str:
    redacted = message
    for key in (
        "SNOWFLAKE_PASSWORD",
        "SNOWFLAKE_PRIVATE_KEY_PASSPHRASE",
        "SNOWFLAKE_TOKEN",
        "SNOWFLAKE_OAUTH_TOKEN",
        "PGPASSWORD",
    ):
        secret = os.environ.get(key)
        if secret:
            redacted = redacted.replace(secret, "***")
    return redacted


def emit_with_schema(
    old_sql: str,
    new_sql: str,
    schema: list[tuple[str, str]],
    *,
    dialect: str,
    cfg: Config,
) -> str:
    columns = [(name, classify_type(typ)) for name, typ in schema]
    stage1 = compile_stage1(
        old_sql, new_sql, columns, dialect=dialect, float_decimals=cfg.float_decimals, key=cfg.key
    )
    stage2 = compile_stage2(
        old_sql, new_sql, columns, dialect=dialect, key=cfg.key, topk=cfg.topk
    )
    return (
        f"-- sameout emit-sql dialect={dialect}\n"
        "-- Stage 1\n"
        f"{stage1};\n\n"
        "-- Stage 2\n"
        f"{stage2};\n"
    )
