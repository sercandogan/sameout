# Changelog

## 0.0.1

Initial release of the SameOut CLI.

- `sameout diff` reports intentional changes against Git and exits 0 for completed comparisons.

- dbt-first CLI: auto-detect `dbt_project.yml`, resolve models from `manifest.json` / compiled SQL, and fall back to a lightweight `ref` / `source` / `config` / `var` preprocessor.
- Zero-config warehouse connections from dbt `profiles.yml`, including `{{ env_var() }}`, `--profile`, `--target`, `--profiles-dir`, and `DBT_PROFILES_DIR`.
- Live Snowflake, Postgres, and DuckDB adapters with 3-stage SQL pushdown. Raw warehouse rows never leave the database.
- `sameout check`, `sameout sql`, `sameout fuzz`, and `sameout dbt` accept dbt-style `--select` / `-s` (`model`, `path:`, `tag:`).
- Slim CI via `--base-manifest`. `sameout fuzz` reads `schema.yml` hints.
- Raw SQL workflows (`sameout query`, non-dbt git repos, DuckDB `--db`) remain supported.
