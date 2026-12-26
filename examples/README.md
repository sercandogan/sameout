# Examples

These files use the public [Jaffle Shop DuckDB](https://github.com/dbt-labs/jaffle_shop_duckdb) dbt project: compiled `orders` SQL, staging tables, and the original seed CSVs.

`old.sql` is the compiled `models/orders.sql` mart. `new.sql` is an equivalent rewrite of that model.

## Build the warehouse

From the repository root:

```bash
duckdb examples/jaffle_shop.duckdb < examples/load.sql
```

## Compare the refactor

```bash
sameout query \
  --old examples/old.sql \
  --new examples/new.sql \
  --db examples/jaffle_shop.duckdb \
  --key order_id \
  --format json
```

## Reproduce the README failure

The original comparison returns `identical`. To see a regression, make a temporary copy that adds 1 to every order total.

```bash
demo=$(mktemp -d)
sed 's/sum(amount) as amount/sum(amount) + 1 as amount/' examples/new.sql > "$demo/changed.sql"
sameout query --old examples/old.sql --new "$demo/changed.sql" --db examples/jaffle_shop.duckdb
```

Expect exit 1. Both queries return 99 rows, but the minimum, mean and maximum of `amount` all increase by 1.

## Inspect the comparison SQL

```bash
sameout sql --old examples/old.sql --new examples/new.sql --dialect snowflake
```

## Fuzz from the staging schema

```bash
sameout fuzz \
  --old examples/old.sql \
  --new examples/new.sql \
  --schema examples/schema.sql \
  --max-examples 50 \
  --seed 0
```

See [NOTICE](NOTICE) for Apache 2.0 attribution.
