# sameout

Use the `sameout` CLI to decide whether two dbt models or SQL queries return the same result. After a refactor, run `sameout check` or `sameout query`, then `sameout fuzz` if you need a minimal counterexample.

```bash
sameout check --base origin/main --format json
sameout check --base origin/main --select fct_orders --base-manifest prod/manifest.json
sameout fuzz --base origin/main --select fct_orders --format json
sameout query --old examples/old.sql --new examples/new.sql --db examples/jaffle_shop.duckdb --format json
sameout sql --base origin/main --select fct_orders --dialect snowflake
```

Do not SELECT raw warehouse rows for comparison. The engine pushes checksums, profiles, and drift metrics into SQL.

Verdicts: `identical`, `equivalent`, `changed`, `unverified`. Exit 3 means the check could not be verified (write SQL, multi-statement SQL, non-determinism, timeout).
