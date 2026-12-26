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

Adding 1 to each order total leaves the row count unchanged. Here's what sameout caught in the [Jaffle Shop example](examples/README.md).

```text
verdict: changed
dialect: duckdb
rows: old=99 new=99 delta=0
failing checks:
  - row_mismatch: normalized rows differ
notes:
  - numeric_drift [amount]: numeric min/max/mean changed
    Metric     Before      After  Delta
    Min             0          1     +1
    Mean    16.888889  17.888889     +1
    Max            58         59     +1
stages_run: 1,2,3
```

**Strict comparison is the default.** Row order can change. Duplicate counts must match. Floating-point and decimal values are rounded to six places by default.

For automation, add `--format json`. `check` exits 1 for a blocking difference. Both commands exit 2 for invalid input and 3 for unverified results.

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

## Statistical equivalence (`sameout.toml`)

Unkeyed comparisons default to **strict** row equality. Set project or per-model `mode = "statistical"` to allow different rows when sameout **proves** equivalence inside configured margins (TOST mean/sum tolerances, PSI/KS/JS caps, row-count and null-rate limits). Verdicts include `equivalent`, `drifted`, and `inconclusive` (when `min_rows` or variance prevent a proof).

```toml
mode = "statistical"

[stats]
confidence = 0.95
min_rows = 100
on_inconclusive = "error"

[stats.margins]
mean_rel_tol = 0.01
psi_max = 0.1
js_max = 0.1

[models.orders]
where = "status = 'paid'"
sample = 10

[models.orders.columns.amount]
mean_rel_tol = 0.005
```

CLI overrides (`--where`, `--sample`, `--exclude-columns`) take precedence over file config.

[Configuration](docs/configuration.md) · [dbt, CI and fuzzing](docs/dbt.md) · [Statistical checks](docs/statistics.md) · [Contributing](CONTRIBUTING.md) · [MIT license](LICENSE)
