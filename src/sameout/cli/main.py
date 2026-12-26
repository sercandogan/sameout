"""CLI entrypoint: parse argv, validate options, then dispatch."""

from __future__ import annotations

from sameout.cli.commands import cmd_check, cmd_dbt, cmd_fuzz, cmd_init, cmd_query, cmd_sql
from sameout.cli.options import (
    CheckOptions,
    DbtListOptions,
    DbtResolveOptions,
    FuzzOptions,
    InitOptions,
    QueryOptions,
    SqlOptions,
)
from sameout.cli.output import write_error
from sameout.cli.parser import build_parser
from sameout.cli.validate import validate_namespace
from sameout.common.errors import SameoutError, UnverifiedError, UsageError
from sameout.engine.models import EXIT_OK, EXIT_UNVERIFIED, EXIT_USAGE


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        namespace = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        return EXIT_USAGE if code not in (0, None) else 0
    try:
        options = validate_namespace(namespace)
        if options is None:
            parser.print_help()
            return EXIT_USAGE
        if isinstance(options, CheckOptions):
            return cmd_check(options)
        if isinstance(options, QueryOptions):
            return cmd_query(options)
        if isinstance(options, SqlOptions):
            return cmd_sql(options)
        if isinstance(options, FuzzOptions):
            return cmd_fuzz(options)
        if isinstance(options, InitOptions):
            return cmd_init(options)
        if isinstance(options, (DbtListOptions, DbtResolveOptions)):
            return cmd_dbt(options)
        parser.print_help()
        return EXIT_USAGE
    except UsageError as exc:
        write_error(str(exc))
        return EXIT_USAGE
    except UnverifiedError as exc:
        write_error(str(exc))
        return EXIT_UNVERIFIED
    except SameoutError as exc:
        write_error(str(exc))
        return exc.exit_code
    except BrokenPipeError:
        return EXIT_OK
    except KeyboardInterrupt:
        write_error("interrupted")
        return 130
    except Exception as exc:  # noqa: BLE001
        write_error(f"sameout failed: {exc}")
        return EXIT_UNVERIFIED
