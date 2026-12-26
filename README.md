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
FAIL amount — shifted +2.4% (limit ±0.5%)
PASS revenue_eur — within ±0.5% (observed +0.04%, 95% range [-0.02%, +0.10%])
INCONCLUSIVE revenue_eur — only 34 rows, too small to prove ±0.5% (use preset = "exact" or widen --where)
```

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

Under the hood, presets still run TOST equivalence, BH FDR, and distributional guards; you only choose how tight the gate is. CLI `--where`, `--sample`, and `--exclude-columns` override the file for one run.

[Configuration](docs/configuration.md) · [dbt, CI and fuzzing](docs/dbt.md) · [Statistical checks](docs/statistics.md) · [Contributing](CONTRIBUTING.md) · [MIT license](LICENSE)
