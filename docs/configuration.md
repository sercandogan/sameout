# Configuration

**No sameout configuration is required.** In a dbt project with a working profile, run `sameout check --base origin/main`. For plain SQL, supply the database, for example `sameout check --base HEAD --db warehouse.duckdb`. Both default to strict comparison without a key.

## Canonical layout

Commit a root-level `sameout.toml` (there is no `[sameout]` wrapper). Pydantic validation uses `extra = "forbid"`, so typos fail at load time. Settings are grouped by concern:

| Section | Purpose |
| --- | --- |
| Top-level / `[models.<name>]` | `mode`, `key`, `require_key`, `exclude_columns`, `where`, `sample`, `timeout_s` |
| `[execution]` | `timeout_s`, `allow_nondeterministic`, default `sample` |
| `[schema]` | Column add/remove/type/order policy |
| `[stats]` | `confidence` (default 0.95), `fdr` (`bh` or `none`), `min_rows`, `on_inconclusive` |
| `[stats.margins]` | `row_count_pct`, `mean_rel_tol`, `sum_rel_tol`, `null_rate_delta`, `psi_max`, `ks_max`, `js_max`, `float_decimals`, `topk` |
| `[checks]` | Per-check `error` / `info` / `off` |
| `[models.<name>.columns.<col>]` | Per-column contracts (`ignore`, `action`, tolerances) |
| `[dbt]` | `project_dir`, manifests, `profile`, `target`, `profiles_dir` |

In statistical mode, a pass means **proven equivalence** within margins (TOST for `mean_rel_tol` / `sum_rel_tol`, distributional caps with optional Benjamini–Hochberg on KS). Too few rows yields `inconclusive` per `on_inconclusive`. CLI `--where`, `--sample`, and `--exclude-columns` override file config.

## Per-model settings

Use the filename without the final `.sql`. Both `models/marts/orders.sql` and `reports/orders.sql` match `[models.orders]`. The match is case-sensitive and independent of dbt. For `query` and `sql --old ... --new ...`, the new filename determines the settings. For Git renames, the new path wins.

```toml
[models.orders]
key = "order_id"

[models.order_items]
key = ["order_id", "product_id"]
float_decimals = 2

[models.daily_revenue]
mode = "statistical"

[models.daily_revenue.checks]
categorical_drift = "info"
```

CLI flags override model settings, which override project defaults. Each model inherits unspecified thresholds and individual check actions. Use model keys instead of a global key when models have different grains.

For a composite key, separate columns with commas or repeat `--key`. Quote the list if it includes spaces. These commands are equivalent.

```bash
sameout check models/order_items.sql --base HEAD --key order_id,product_id
sameout check models/order_items.sql --base HEAD --key "order_id, product_id"
sameout check models/order_items.sql --base HEAD --key order_id --key product_id
```

The warehouse groups by the complete tuple, including NULLs. Each key column matches exactly. Rounding applies to non-key numeric values. JSON findings use a string for one key and an array for a composite key.

## Allow an intentional schema change

By default, any detected schema change fails the check. To add a column to `orders.sql` and still check the existing values, use this policy in `sameout.toml`.

```toml
[models.orders.schema]
allow_added_columns = true
allow_removed_columns = false
allow_type_changes = false
allow_reordered_columns = false
```

Use `[schema]` for project defaults. Models inherit each option separately. All four default to false.

Allowed changes appear in `schema_changes`. sameout compares shared columns by name in the warehouse using the selected comparison mode. A passing result with a schema change is `equivalent`. Values in new or removed columns are unchecked. If no columns remain in common, the check fails.

Order refers to the relative order of shared columns. Type changes refer to changes between type categories, such as integer to string. When allowed, sameout compares those values as warehouse text, so `12` and `'012'` differ under strict comparison. A key cannot change type category.

## Configuration files

For `check` and `query`, commit a `sameout.toml` to share your policy. For a personal default, set `SAMEOUT_CONFIG` to a TOML file. The CLI uses the first available file in this order.

1. An explicit `--config PATH`
2. `sameout.toml` in the working directory, then the Git root for `check`
3. The file named by `SAMEOUT_CONFIG`

Files do not merge. Use `--mode strict` or `--mode statistical` to override the selected file for one run. Use `--timeout SECONDS` to override `timeout_s` for one run. `timeout_s` defaults to 30 and must be greater than 0. Raise it for large warehouse scans; a timeout exits 3 as `unverified`. A resolved key always requires equality. Disallowed schema changes and unverified comparisons still block success.

For example, this project allows statistical equivalence and reports categorical drift without failing the comparison. Omitted statistical checks default to `"error"`. An unknown check or invalid action exits 2.

```toml
mode = "statistical"
nonfinite_rate_delta = 0.01
numeric_psi = 0.15
categorical_psi = 0.20

[checks]
row_count = "error"
null_rate = "error"
nonfinite_rate = "error"
numeric_drift = "error"
categorical_drift = "info"
```

| Check | When it triggers |
| --- | --- |
| `row_count` | Relative row count change exceeds `row_count_pct` |
| `null_rate` | Absolute NULL fraction change exceeds `null_rate_delta` |
| `nonfinite_rate` | NaN or infinity fraction change exceeds `nonfinite_rate_delta` (defaults to `null_rate_delta`) |
| `numeric_drift` | Rounded minimum, maximum, or mean changes, or PSI reaches `numeric_psi` (defaults to `psi`) |
| `categorical_drift` | PSI reaches `categorical_psi` (defaults to `psi`) or Jensen-Shannon divergence reaches `js` |

For keyed comparisons, `fanout` reports increases in duplicate keys or maximum rows per key. `key_groups` reports a change in the number of distinct groups. Both default to `"info"`. Set either to `"off"` under `[checks]` to hide that diagnostic. This never suppresses a keyed mismatch.

The following example uses strict keyed comparison.

```toml
row_count_pct = 0.0
psi = 0.1
null_rate_delta = 0.0
float_decimals = 6
allow_nondeterministic = false
timeout_s = 30

[models.fct_orders]
key = "order_id"

[snowflake]
account = "xy12345.us-east-1"
user = "analyst"
warehouse = "TRANSFORM"
database = "ANALYTICS"
schema = "PUBLIC"
role = "ANALYST"

[dbt]
project_dir = "."
manifest = "target/manifest.json"
```

[Understand the statistical checks](statistics.md) · [Connect a dbt project](dbt.md)
