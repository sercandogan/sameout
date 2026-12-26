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
