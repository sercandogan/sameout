---
name: sameout
description: After refactoring a dbt model or SQL query, run sameout check and sameout fuzz to prove the result numbers did not change, without fetching warehouse rows.
---

# sameout

SQLFluff checks style. sameout proves a refactored dbt model returns the same numbers.

## When to run

- A dbt model was rewritten (`ref`, join order, CTE, filters, incremental logic).
- A PR changes `models/**/*.sql`.
- You need a counterexample, not just a checksum mismatch.

## Setup

```bash
sameout init    # optional: ~10-line sameout.toml with preset = "balanced"
```

Default terminal output is plain English (`PASS` / `FAIL` / `INCONCLUSIVE`). Use `--format json` or `-v` for PSI, KS, and TOST fields.

## dbt + Snowflake

```bash
# Zero-config inside a dbt repo with profiles.yml (balanced ±0.5%)
sameout check --base origin/main --format json

# Slim CI against a production manifest
sameout check --base origin/main --select fct_orders --base-manifest prod/manifest.json --format json

# Fuzz using schema.yml hints
sameout fuzz --base origin/main --select fct_orders --max-examples 50 --seed 0 --format json

# Emit warehouse SQL without credentials
sameout sql --base origin/main --select fct_orders --dialect snowflake
```

## Raw SQL

```bash
sameout query --old examples/old.sql --new examples/new.sql --db examples/jaffle_shop.duckdb --key order_id --format json
sameout check path/to/query.sql --base origin/main --db warehouse.duckdb --format json
sameout fuzz --old examples/old.sql --new examples/new.sql --schema examples/schema.sql --max-examples 50 --seed 0 --format json
```

## Intentional changes

Run `sameout diff --base HEAD --format json` to review an intentional edit. Compare row counts, totals, distinct counts, and schema changes to the requested outcome. A completed diff exits 0 even when the verdict is `changed`. Report any uncertainty about whether the observed differences were intended.

## Interpret check, query and fuzz results

- `identical` / `equivalent`: exit 0
- `changed` / `drifted`: exit 1. For `fuzz`, read `counterexample.tables`.
- `inconclusive`: exit 3 when the sample is too small to prove the preset tolerance
- usage error: exit 2
- `unverified`: exit 3 (write SQL, multi-statement SQL, `NOW`/`RANDOM`/`UUID`, timeout, or newly added SQL with no base version)

Do not `SELECT` raw warehouse rows to diff them in Python. Let sameout push the comparison into SQL.
