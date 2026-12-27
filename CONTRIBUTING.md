# Contributing to sameout

Use Python 3.11 or newer. From the repository root, create a local environment and run the checks.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
pre-commit install --hook-type pre-commit --hook-type commit-msg
python -m pytest
ruff check src tests
mypy src/sameout
```

Write commit messages with Commitizen, for example `feat: raise warehouse timeouts for large scans`. The commit-msg hook rejects messages that are not conventional commits.

## Follow one comparison

Start with `test_project_and_individual_comparison_policy` in [test_cli.py](tests/test_cli.py). It swaps two amounts while keeping every column distribution unchanged. Strict mode must fail. Statistical mode can pass. Adding a key must catch the swap.

| Question | Where to look |
| --- | --- |
| Which settings apply? | [Config and file discovery](src/sameout/config/settings.py), then [CLI overrides](src/sameout/cli/resolve.py) |
| Which SQL runs? | [Stage 1 row comparison and Stage 2–3 metrics](src/sameout/sqlgen/compile.py) |
| Where are aggregate metrics prepared? | `_column_reports` and `_key_metrics` in [check.py](src/sameout/engine/check.py) |
| Which findings fail the run? | `evaluate` in [checks.py](src/sameout/engine/checks.py) |
| What does automation receive? | [Verdicts and exit codes](src/sameout/engine/models.py) and [CLI output](src/sameout/cli/output.py) |

## Adding a check

Start with `null_rate` in [checks.py](src/sameout/engine/checks.py). If the metric is already available, leave SQL execution and the comparison engine alone.

1. Add a test in [test_checks.py](tests/test_checks.py) with a small `ColumnReport`, `RowMetrics`, or `KeyMetrics`. Run `python -m pytest tests/test_checks.py` without a database.
2. Add a typed action to `StatisticalChecks` in [settings.py](src/sameout/config/settings.py). Put per-model thresholds on `ModelSettings` so project defaults and model overrides both work.
3. Write a function in [checks.py](src/sameout/engine/checks.py) that returns `Finding` when the check triggers and `None` otherwise. Keep severity decisions in `evaluate`.
4. Call it in `evaluate` alongside its typed setting, for example `add(null_rate(column, cfg), actions.null_rate)`.
5. Document the option in the [configuration guide](docs/configuration.md) and test the CLI exit code.

## Documenting a statistical check

Answer these five questions in the [statistics guide](docs/statistics.md) whenever you add or change a check.

1. **What does it measure?** Define the metric in plain language and give its units.
2. **Why does it matter?** Name a SQL mistake or intentional change it can reveal.
3. **What does it look like?** Show before and after values. Verify the calculation with sameout.
4. **When does it fail?** Give the default threshold and explain what happens exactly at the boundary. Say when a metric is diagnostic only.
5. **How do users configure it?** Show the TOML setting or state that the metric has no setting.

Use [the order status example](docs/statistics.md#reading-psi-and-js-together) as a reference. Keep the CLI help and [configuration guide](docs/configuration.md) consistent with the example.

## Changing a check

Write a failing test that shows the wrong verdict before editing the implementation. For a new statistical check, test both a blocking error and an informational finding. Assert the exit code and the finding code so an unrelated failure cannot satisfy the test.

Keep result rows in the warehouse. Return aggregate metrics only. Test generated SQL against DuckDB and run the dialect parsing tests. Mention which live adapters you exercised when submitting a change.

## Adding a SQL dialect

Keep connection handling and execution in the adapter. Add a subclass of [Dialect](src/sameout/sqlgen/dialects/base.py) for warehouse SQL and register it in [the registry](src/sameout/sqlgen/dialects/__init__.py). The compiler calls the dialect for casts, hashes, percentiles and numeric impact queries. Prefer overriding a fragment such as `difference_operand` when the shared algorithm works. Override `wasserstein_sql` or `paired_sql` for a different query plan, preserving the aggregate columns `kind`, `column_name`, `metric` and `value`.

For distribution checks, the dialect can replace these complete queries.

| Method | Result |
| --- | --- |
| `categorical_profile_sql(side, name, topk)` | Stage 2 category counts for one side, with a `side` column and `kind = topk` |
| `categorical_counts_sql(name, topk_values)` | Stage 3 counts aligned to the baseline categories, with `old:` and `new:` metric prefixes |
| `numeric_drift_sql(name, edges)` | Stage 3 numeric metrics `psi`, `ks`, `n_old` and `n_new` |
| `psi_sql(name, edges)` and `ks_sql(name, edges)` | One Stage 3 metric row each. Override either independently to keep the shared finite counts. |

The default numeric query exposes `sameout_bins` with `bin`, `n_old`, `n_new`, `tot_old` and `tot_new`. Individual score queries may use these bins or read `sameout_old` and `sameout_new` directly. Keep each query compatible with `UNION ALL`. Use the dialect’s `q` for identifiers and `literal` for strings.

Run `python -m pytest tests/test_dialects.py tests/test_warehouse_contract.py`. DuckDB runs locally. PostgreSQL 16 runs in CI. To exercise a live adapter locally, install the corresponding optional extra and set `SAMEOUT_TEST_POSTGRES_DSN` or `SAMEOUT_TEST_SNOWFLAKE_DSN` to a test connection URL. The contract uses synthetic SELECTs with no user tables. Snowflake queries may consume warehouse credits. BigQuery supports SQL generation only.
