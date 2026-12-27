# sameout

**Open-source SQL regression testing and change analysis for humans and AI agents.**

sameout compares your SQL changes against a Git revision and reports what changed in the results. The comparison runs inside your warehouse.

## Check a dbt change

Requires Python 3.11+. From the [v0.0.1 source directory](https://github.com/sercandogan/sameout/tree/v0.0.1), run one of these commands.

```bash
pip install .                # DuckDB
pip install '.[postgres]'    # PostgreSQL 14+
pip install '.[snowflake]'   # Snowflake
```

Edit a model, then run this from your dbt project. sameout uses your existing `profiles.yml`.

```bash
sameout check --base origin/main
```

Use `--base HEAD` to check uncommitted edits against your last commit. Add `--select orders` to check one model.

## Review an intentional change

```bash
sameout diff --base HEAD --select orders --format json
```

Use `diff` to see the impact of a change, such as excluding returned orders. Compare the row counts, amount totals and distinct customer counts with what you expected. Exit 0 means the analysis finished, even when the verdict is `changed`. Use `check` to enforce your rules.

## Read the check result

Default terminal output is plain English (no statistics jargon). Add `-v` or `--format json` when you want PSI, KS, and TOST details.

```text
PASS query — rows differ, aggregate checks passed (±0.5%)
2 rows → 2 rows (delta=+0)
Unmatched rows — 2 old-only (100%), 2 new-only (100%)
```

Here, two orders exchanged amounts. The aggregate checks pass even though both rows changed. Use `--key order_id` to catch reassignment. Unmatched counts include duplicate copies. One replacement contributes one old-only and one new-only row.

With `--key order_id`, a swap of 10 and 20 between two orders gives this breakdown for the amount column.

```text
amount — 2 of 2 matched pairs changed (100.00%), 1 increased, 1 decreased
  Mean change +0, mean absolute change 10, largest increase +10, largest decrease -10
  Distribution distance (Wasserstein) 0 in column units
```

The same amounts still appear in the distribution, but each order changed by 10. The keyed check fails. For numeric changes, the report also shows shifts in the median, P95 and P99. JSON exposes these diagnostics as `columns[].paired`, `columns[].quantiles` and `columns[].wasserstein_1`. No additional settings are required.

**Zero-config** `sameout check` uses the **balanced** preset (±0.5% equivalence). Use `preset = "exact"` or `--mode strict` for byte-for-byte normalized rows. With a `key`, values per key must match regardless of preset.

`check` exits 1 for `changed` / `drifted`, 2 for usage errors, 3 for `unverified` or `inconclusive` (when the sample cannot prove the configured tolerance).

## Compare two SQL files without dbt

```bash
sameout query --old old.sql --new new.sql --db warehouse.duckdb
```

## Optional model keys

Add keys to `sameout.toml` for duplicate and join diagnostics. Each section matches the SQL filename without `.sql`.

```toml
[models.orders]
key = "order_id"

[models.order_items]
key = ["order_id", "product_id"]
```

## `sameout.toml` (optional)

```bash
sameout init          # writes a commented starter file (refuses to overwrite)
sameout init --force  # replace an existing sameout.toml
```

```toml
preset = "balanced"   # exact | tight (±0.1%) | balanced (±0.5%) | loose (±2%)
# tolerance = 0.001  # optional override, e.g. ±0.1%

[models.orders]
key = "order_id"
where = "status = 'paid'"
sample = 10
ignore_drift = ["updated_at"]

[models.orders.columns.amount]
tolerance = 0.001
```

For a repeatable statistical sample, use `--sample 10 --sample-by order_id` without a comparison key. With a key, sampling uses that key by default and checks the selected groups exactly. A sample can miss rare changes. Use `--sample 100` for full coverage.

[Configuration](docs/configuration.md) · [Execution and benchmarks](docs/execution.md) · [dbt, CI and fuzzing](docs/dbt.md) · [Statistical checks](docs/statistics.md) · [Contributing](CONTRIBUTING.md) · [MIT license](LICENSE)
