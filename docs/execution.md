# Comparison execution

The default is `auto`. To control reuse, set one option in `sameout.toml`.

```toml
[execution]
strategy = "auto"  # auto | inline | temporary
```

- **inline** embeds the two inputs in each stage. Use it when most refactors return identical rows, or when you want to avoid temporary DDL.
- **temporary** stores each scoped input once and reuses it across stages. Consider this for expensive models that frequently reach diagnostics. It requires DuckDB or a Snowflake session opened by sameout. Unsupported connections return a usage error.
- **auto** uses a DuckDB plan estimate for each grouped input when the two SQL strings differ. It stays inline elsewhere, including PostgreSQL's read-only transaction and Snowflake.

## How auto decides

Reusing a result pays off when the work saved in later stages exceeds the cost of writing and rereading the result. A join that reduces millions of facts to a few thousand groups is a candidate. Copying an entire table can cost more than scanning it again.

DuckDB uses `EXPLAIN (FORMAT JSON)` without running the comparison query. A side qualifies when its largest estimated source scan is at least 1 million rows and its estimated output is positive, at most 100,000 rows and at most one eighth of that scan. Missing estimates keep the query inline. These are starting heuristics. The planner cannot predict whether stage one will find a difference, and row counts do not measure bytes or query cost.

The engine validates both queries and checks schemas first. It applies filters and sampling before projecting comparison columns and keys into uniquely named session tables. It attempts to drop each table on success or error. No results are cached between comparisons. The two tables are created in separate statements, so use stable sources when a consistent snapshot matters. Temporary storage can incur warehouse costs. SQL emitted by `sameout sql` stays inline.

## Shared aggregates

All strategies combine row counts and checksums per side. The profile stage collects scalar metrics and quantiles in batches of up to 32 columns and computes key counts once per side. Paired diagnostics share one key grouping per batch. Batching bounds the width of each aggregate on wide models. Categorical and distribution queries retain their dialect overrides.

The SQL layouts live in [packaged templates](../src/sameout/sqlgen/templates). Python builds the variable projections, quotes identifiers and literals, and selects dialect-specific expressions. Template substitution happens once, so braces in the input SQL remain literal.

## Local benchmark

Median elapsed milliseconds for seven comparisons after one warm-up, using DuckDB 2.0.1 in memory with two threads. The baseline uses commit `16d007a`. Inline includes the new aggregate consolidation. Timings include SQL generation, planning, execution and cleanup. Fixture setup and a separate profiling pass are excluded.

| Fixture | Result | Before | Inline | Auto | Temporary |
| --- | --- | ---: | ---: | ---: | ---: |
| 1,000 selected rows | Identical SQL | 23.0 | 6.0 | 5.8 | 7.5 |
| 1,000 selected rows | Changed | 96.1 | 75.3 | 73.9 | 84.6 |
| 250k rows, six columns | Identical SQL | 212.4 | 88.9 | 91.1 | 95.4 |
| 250k rows, six columns | Changed | 725.1 | 565.4 | 559.0 | 598.7 |
| 250k to 2k groups | Identical SQL | 24.3 | 9.9 | 7.8 | 10.6 |
| 250k to 2k groups | Changed | 100.3 | 81.7 | 86.3 | 84.6 |
| 5M to 2k groups | Identical SQL | 36.7 | 20.7 | 19.6 | 33.7 |
| 5M to 2k groups | Different SQL, equal rows | 35.8 | 20.8 | 35.4 | 33.3 |
| 5M to 2k groups | Changed | 142.4 | 118.0 | 105.4 | 104.6 |

The changed 5M rollup took 26% less time with auto than before and 11% less than inline. Physical scan operators on the original facts and dimension tables fell from six to four. The equal-row rewrite stopped after stage one, so auto used four scans versus two inline and took 70% longer than inline. These counts exclude scans of temporary tables. They cannot establish warehouse billing savings. Small timing differences vary across runs.

### Reproduce from the repository root

```bash
baseline=$(mktemp -d)
git archive 16d007a src | tar -xf - -C "$baseline"
for strategy in baseline inline auto temporary; do
  source_dir=src
  if [ "$strategy" = baseline ]; then
    source_dir="$baseline/src"
  fi
  export PYTHONPATH="$source_dir"
  .venv/bin/python benchmarks/execution.py --strategy "$strategy" --repeats 7
  .venv/bin/python benchmarks/execution.py --strategy "$strategy" --repeats 7 --case rollup --rows 5000000
  .venv/bin/python benchmarks/execution.py --strategy "$strategy" --repeats 7 --case rollup --rows 5000000 --equivalent
done
```
