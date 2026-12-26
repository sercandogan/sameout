# Working with dbt

## Connect to Snowflake

```bash
# from the sameout source directory
pip install '.[snowflake]'
# from a dbt repo with profiles.yml
sameout check --base origin/main --format json
sameout check --base origin/main --select fct_orders --key order_id
sameout check --base origin/main --base-manifest prod/manifest.json
sameout fuzz --base origin/main --select fct_orders --max-examples 50 --seed 0
sameout sql --base origin/main --select fct_orders
sameout dbt list -s tag:finance
```

No `--db` or `--dsn` is required when the active `profiles.yml` target is present. sameout looks for profiles in `--profiles-dir`, `DBT_PROFILES_DIR`, the project directory, then `~/.dbt/profiles.yml`. `--profile` and `--target` select the output. `{{ env_var('NAME') }}` and `{{ env_var('NAME', 'default') }}` are expanded; other Jinja is rejected.

Connection flags take precedence over environment variables, followed by `sameout.toml` and the active dbt target.

## Review an intentional change

```bash
sameout diff --base origin/main
sameout diff --base HEAD --select orders --format json
sameout diff models/orders.sql --base HEAD --format markdown
```

A completed comparison exits 0 even if data or schema changed. Invalid input exits 2. An unverified model, including one with no baseline or an incomplete diagnostic query, exits 3 even when another model changed.

For one model, read `path`, `verdict`, `schema_changes`, `rows`, `columns`, and `findings` at the top level. For multiple models, inspect each entry in `checks`. An empty `checks` array means no SQL changes were found. A verdict of `equivalent` can still mean rows differ in statistical mode.

When rows differ and schemas match, the warehouse computes totals for finite numeric values outside the configured key. Compare `old_total` and `new_total` for measures such as revenue, and `old_distinct` and `new_distinct` for identifiers. Summary statistics alone cannot establish that the intended rows changed. Reconcile the deltas against the requested business rule before approving a change.

## Slim CI

```bash
dbt compile
sameout check --base origin/main \
  --manifest target/manifest.json \
  --base-manifest prod/manifest.json \
  --format markdown
```

`--base-manifest` compares the PR models with a production/main manifest, the same Slim CI shape dbt itself uses. Git checks never rewrite the working tree.

Large models still run a full warehouse comparison. Raise `timeout_s` in `sameout.toml`, or pass `--timeout`, when a scan needs more than 30 seconds. Size the warehouse for two full evaluations of the model SQL. A timeout exits 3 as `unverified`.

## `sameout fuzz` from `schema.yml`

```bash
sameout fuzz --base origin/main --select fct_orders --max-examples 50 --seed 0 --format json
```

Fuzz reads column names, types, and `not_null` / `unique` / `accepted_values` hints from `schema.yml` or `manifest.json`, then searches for a minimal synthetic counterexample. No warehouse extract is required. If a generated case fails to execute and no counterexample is found, fuzz exits 3. A successful empty-table comparison cannot clear a failed nonempty case.

## dbt model resolution

Comparisons reuse compiled head SQL when the manifest's source matches the current model. If the source is missing or stale, sameout uses the current file with its lightweight preprocessor or runs dbt when requested with `--dbt-compile`. A standalone cached file under `target/compiled/` cannot establish that it belongs to the current edit. Use `--base-manifest` for a separately compiled baseline.

The preprocessor handles `config`, `ref`, `source`, `var`, and `is_incremental`. A missing required variable exits 3. Custom macros require compiled SQL. Recompile after changing macros or project variables because a matching model file alone cannot detect those changes.

`--select` / `-s` accepts model names, `path:models/marts`, and `tag:finance`. Repeat `-s` or separate selectors with spaces or commas.

## Agents

See [skills/sameout/SKILL.md](../skills/sameout/SKILL.md), [AGENTS.md](../AGENTS.md), and [CLAUDE.md](../CLAUDE.md).
