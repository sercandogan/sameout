# Configuration

**No configuration is required.** `sameout check` defaults to the **balanced** preset (±0.5% statistical equivalence). Use `sameout init` to write a short starter `sameout.toml`, or `preset = "exact"` when you need strict row equality.

## Canonical layout

Commit a root-level `sameout.toml` (no `[sameout]` wrapper). Validation uses `extra = "forbid"`, so typos fail at load time with a clear error.

| Setting | Where | Purpose |
| --- | --- | --- |
| `preset` | root, `[models.<name>]` | `exact` \| `tight` (±0.1%) \| `balanced` (±0.5%, default) \| `loose` (±2%) |
| `tolerance` | root, models | Optional single relative tolerance override (e.g. `0.001` = ±0.1%) |
| `key` | root, models | Grain for keyed comparison |
| `exclude_columns` | root, models | Drop columns from comparison SQL |
| `ignore_drift` | root, models | Column names where numeric/categorical drift is reported as info |
| `where`, `sample` | root, models | Pushdown filters (warehouse SQL) |
| `timeout_s` | root, models | Query timeout |
| `[dbt]` | root | `project_dir`, `profile`, `target`, `profiles_dir`, manifests, `compile` |
| `[snowflake]` | root | Snowflake connection fields |
| `[models.<name>.columns.<col>]` | per column | `tolerance`, `ignore`, or `ignore_drift` only |

Presets map internally to TOST margins, Benjamini–Hochberg FDR on KS, `min_rows`, distributional caps, `on_inconclusive`, and related engine settings. You do not configure those knobs in TOML.

## Example

```toml
preset = "balanced"
key = "order_id"
timeout_s = 120

[models.fct_orders]
where = "is_deleted = false"
sample = 10
ignore_drift = ["updated_at"]

[models.fct_orders.columns.amount]
tolerance = 0.001

[dbt]
project_dir = "."
```

## Per-model settings

Use the SQL filename without `.sql`. `reports/orders.sql` matches `[models.orders]`. For `query` / `sql --old … --new …`, the **new** filename selects `[models.<stem>]`. Git renames use the new path.

CLI flags override model settings, which override project defaults: `--key`, `--where`, `--sample`, `--exclude-columns`, `--timeout`, `--mode strict` (→ `preset = "exact"`), `--mode statistical` (→ `balanced` if no preset set), `-v` for raw statistics.

## Configuration files

1. `--config PATH`
2. `sameout.toml` in the working directory, then the Git root for `check`
3. `SAMEOUT_CONFIG`

Files do not merge. A resolved key from config or `--key` must exist in the query output (exit 2 if missing).

## Plain output vs verbose

Terminal output summarizes pass/fail in plain language. `--format markdown` does the same in a fenced block. `--verbose` / `--format json` add PSI, KS, Jensen–Shannon, BH-adjusted p-values, and TOST metadata.
