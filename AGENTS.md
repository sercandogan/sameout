# sameout

dbt-first SQL result-equivalence gate. SQLFluff checks style. sameout proves a refactored dbt model returns the same numbers. Do not download warehouse result rows to diff them in Python.

```bash
sameout check --base origin/main --format json
sameout check --base origin/main --select fct_orders --base-manifest prod/manifest.json
sameout fuzz --base origin/main --select fct_orders --max-examples 50 --seed 0
sameout sql --base origin/main --select fct_orders --dialect snowflake
sameout query --old examples/old.sql --new examples/new.sql --db examples/jaffle_shop.duckdb --key order_id --format json
```

Inside a dbt repo with `profiles.yml`, `sameout check` needs no connection flags. Exit codes: 0 identical/equivalent, 1 changed or fuzz counterexample, 2 usage, 3 unverified or inconclusive.

Only one SELECT/WITH statement is allowed. Multi-statement files and non-deterministic functions (`NOW`, `RANDOM`, `UUID`, …) yield exit 3 unless `allow_nondeterministic` is set for the latter.

Zero-config check uses `preset = "balanced"` (±0.5% statistical equivalence). Use `preset = "exact"` or `--mode strict` for normalized row equality. With an explicit `--key`, compare normalized row multiplicities per key in warehouse SQL; drift cannot override a keyed mismatch. Plain terminal output is default; use `-v` or `--format json` for PSI/KS/TOST details. `sameout init` writes a starter `sameout.toml`.

For CLI changes, reproduce defects with a failing regression test first. Run `python -m pytest` from the repository root after changes and report the result. Use `.venv/bin/python` when the project environment is not activated.
