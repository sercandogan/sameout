# sameout

dbt-first SQL result-equivalence gate. SQLFluff checks style. sameout proves a refactored dbt model returns the same numbers. Do not download warehouse result rows to diff them in Python.

```bash
sameout check --base origin/main --format json
sameout check --base origin/main --select fct_orders --base-manifest prod/manifest.json
sameout fuzz --base origin/main --select fct_orders --max-examples 50 --seed 0
sameout sql --base origin/main --select fct_orders --dialect snowflake
sameout query --old examples/old.sql --new examples/new.sql --db examples/jaffle_shop.duckdb --key order_id --format json
```

Inside a dbt repo with `profiles.yml`, `sameout check` needs no connection flags. Exit codes: 0 identical/equivalent, 1 changed or fuzz counterexample, 2 usage, 3 unverified.

Only one SELECT/WITH statement is allowed. Multi-statement files and non-deterministic functions (`NOW`, `RANDOM`, `UUID`, …) yield exit 3 unless `allow_nondeterministic` is set for the latter.

Default to strict normalized row equality. Statistical equivalence requires explicit opt-in and applies only without a resolved key. With an explicit `--key`, compare normalized row multiplicities per key in warehouse SQL. Drift is diagnostic and cannot override a keyed mismatch.

For CLI changes, reproduce defects with a failing regression test first. Run `python -m pytest` from the repository root after changes and report the result. Use `.venv/bin/python` when the project environment is not activated.
