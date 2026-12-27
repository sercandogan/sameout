"""argparse definitions for the sameout CLI.

This module only splits argv into raw values. Validation lives in
``sameout.cli.validate``.
"""

from __future__ import annotations

import argparse

from sameout import __version__
from sameout.sqlgen.dialects import SUPPORTED_DIALECTS


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sameout",
        description="SQL regression testing and change analysis for humans and AI agents.",
    )
    parser.add_argument("--version", action="version", version=f"sameout {__version__}")
    sub = parser.add_subparsers(dest="command")

    for name, description in (
        ("check", "Compare SQL against Git and exit 1 for changes that fail the gate"),
        ("diff", "Explain SQL result changes against Git. Completed comparisons exit 0, even when rows differ."),
    ):
        command = sub.add_parser(name, help=description, description=description)
        command.add_argument("path", nargs="?", help="Model or SQL file path (default: changed models or *.sql)")
        command.add_argument("--base", required=True, help="Git ref for the old SQL")
        _add_db_args(command)
        _add_shared_compare_args(command, emit_sql=name == "check")
        _add_dbt_args(command)

    query = sub.add_parser("query", help="Compare two SQL files")
    query.add_argument("--old", required=True, help="Old SQL file")
    query.add_argument("--new", required=True, help="New SQL file")
    _add_db_args(query)
    _add_shared_compare_args(query, emit_sql=True)
    _add_dbt_args(query)

    sqlp = sub.add_parser("sql", help="Emit dialect-native check SQL without a database")
    sqlp.add_argument("path", nargs="?", help="SQL file path for git-aware emit")
    sqlp.add_argument("--old", help="Old SQL file")
    sqlp.add_argument("--new", help="New SQL file")
    sqlp.add_argument("--base", help="Git ref for the old SQL")
    sqlp.add_argument(
        "--dialect",
        choices=SUPPORTED_DIALECTS,
        default=None,
        help="Target SQL dialect (default: dbt profile type, else duckdb)",
    )
    _add_key_arg(sqlp)
    sqlp.add_argument("--config", help="Path to sameout.toml")
    sqlp.add_argument("--allow-nondeterministic", action="store_true")
    _add_dbt_args(sqlp)

    fuzz = sub.add_parser("fuzz", help="Find a minimal counterexample with Hypothesis")
    fuzz.add_argument("path", nargs="?", help="SQL file path for git-aware fuzz")
    fuzz.add_argument("--old", help="Old SQL file")
    fuzz.add_argument("--new", help="New SQL file")
    fuzz.add_argument("--base", help="Git ref for the old SQL")
    fuzz.add_argument("--schema", help="CREATE TABLE DDL file")
    fuzz.add_argument("--db", help="DuckDB path used to introspect schema when --schema is omitted")
    fuzz.add_argument("--max-examples", type=int, default=50)
    fuzz.add_argument("--seed", type=int, default=0)
    fuzz.add_argument("--format", choices=("json", "text"), default="text")
    fuzz.add_argument("--config", help="Path to sameout.toml")
    fuzz.add_argument("--allow-nondeterministic", action="store_true")
    fuzz.add_argument(
        "--timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Search timeout in seconds; overrides timeout_s",
    )
    _add_dbt_args(fuzz)

    init = sub.add_parser("init", help="Write a starter sameout.toml")
    init.add_argument("--force", action="store_true", help="Overwrite an existing sameout.toml")

    dbt = sub.add_parser("dbt", help="Inspect or resolve dbt models")
    dbt_sub = dbt.add_subparsers(dest="dbt_command")
    dbt_list = dbt_sub.add_parser("list", help="List dbt model SQL files")
    _add_dbt_args(dbt_list)
    dbt_list.add_argument("--config", help="Path to sameout.toml")
    dbt_resolve = dbt_sub.add_parser("resolve", help="Print resolved SQL for a dbt model")
    dbt_resolve.add_argument("path", nargs="?", help="dbt model path")
    _add_dbt_args(dbt_resolve)
    dbt_resolve.add_argument("--config", help="Path to sameout.toml")
    return parser


def _add_db_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--db",
        help="DuckDB path, fixture dir, Postgres DSN, or snowflake:// DSN",
    )
    parser.add_argument("--dsn", help="Warehouse DSN; overrides --db when both are set")
    parser.add_argument(
        "--adapter",
        choices=("duckdb", "postgres", "snowflake"),
        help="Force a warehouse adapter",
    )


def _add_key_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--key",
        action="extend",
        type=lambda value: [name.strip() for name in value.split(",")],
        metavar="COLUMN[,COLUMN...]",
        help="Key columns, comma-separated or supplied with repeated --key flags",
    )


def _add_shared_compare_args(parser: argparse.ArgumentParser, *, emit_sql: bool) -> None:
    parser.add_argument("-v", "--verbose", action="store_true", help="Show PSI, KS, and other raw statistics")
    parser.add_argument(
        "--mode", choices=("strict", "statistical"), help='Shorthand: strict → preset "exact", statistical → "balanced"'
    )
    parser.formatter_class = argparse.RawDescriptionHelpFormatter
    parser.epilog = """Reading the results
  Default output is plain English. Use -v / --verbose or --format json for PSI, KS, and TOST details.
  preset "exact" requires matching rows. Other presets check aggregates against limits (balanced: ±0.5%).
  With a key, row values per key must match. ignore_drift lists columns where drift is informational only.

  row_count          Relative change in the number of rows.
  null_rate          Change in the share of NULL values.
  nonfinite_rate     Change in the share of NaN and infinite values.
  numeric_drift      Mean, total, or numeric distribution outside limits.
  categorical_drift  Change in shares of the most common baseline values.

  PSI (Population Stability Index) measures shifts across buckets.
  Jensen-Shannon divergence compares category shares to their midpoint.
  Larger scores mean more drift. Neither score is a percentage.
  Binned KS measures the largest gap between cumulative shares.
  Benjamini-Hochberg adjusts approximate KS p-values across columns.
  The KS distance has a preset limit. Its p-values are diagnostic only. Use --format json for details."""
    _add_key_arg(parser)
    parser.add_argument("--config", help="Path to sameout.toml")
    parser.add_argument("--format", choices=("json", "text", "markdown"), default="text")
    parser.add_argument("--allow-nondeterministic", action="store_true")
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Warehouse statement timeout in seconds; overrides timeout_s",
    )
    parser.add_argument("--where", help="SQL predicate applied to both sides (overrides config)")
    parser.add_argument(
        "--sample",
        type=float,
        default=None,
        metavar="PCT",
        help="Repeatable sample percentage by --sample-by or --key",
    )
    parser.add_argument(
        "--sample-by",
        action="extend",
        type=lambda value: [name.strip() for name in value.split(",")],
        metavar="COLUMN[,COLUMN...]",
        help="Stable sampling columns, independent of the comparison key",
    )
    parser.add_argument(
        "--exclude-columns",
        action="append",
        default=None,
        metavar="COLUMN",
        help="Column omitted from comparison (repeatable)",
    )
    if emit_sql:
        parser.add_argument("--emit-sql", action="store_true", help="Print check SQL instead of executing")
    parser.add_argument("--dialect", choices=SUPPORTED_DIALECTS, default=None)


def _add_dbt_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dbt", action="store_true", help="Treat SQL files as dbt models")
    parser.add_argument("--dbt-project", help="Path to a dbt project directory")
    parser.add_argument("--manifest", help="Path to dbt target/manifest.json")
    parser.add_argument("--base-manifest", help="Path to the base/prod dbt manifest for Slim CI")
    parser.add_argument(
        "--dbt-compile",
        action="store_true",
        help="Run dbt compile when a manifest is missing",
    )
    parser.add_argument("--profile", help="dbt profile name; defaults to dbt_project.yml profile")
    parser.add_argument("--target", help="dbt target name; defaults to the profile target")
    parser.add_argument("--profiles-dir", help="Directory containing profiles.yml")
    parser.add_argument(
        "-s",
        "--select",
        action="append",
        default=[],
        help="dbt-style model selector: name, path:..., or tag:...; repeat or comma/space separate",
    )
