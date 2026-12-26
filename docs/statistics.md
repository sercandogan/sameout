# Reading the statistics

Run `sameout check --help` or `sameout query --help` for a short guide. Use `--format json` for scores and per-column profiles. Identical results stop at Stage 1, so you only see distribution metrics when rows differ.

**When can a check fail the run?** Strict mode and keyed comparisons require matching normalized rows. The statistics help explain a mismatch. Only unkeyed `mode = "statistical"` lets profiles decide whether different rows can pass. A completed `sameout diff` exits 0 even when it reports changes. Each statistical check in `sameout check` defaults to `"error"`. Set a check to `"info"` to report it without failing the run.

## Counts and rates

- **Row count** (`row_count`) measures the absolute change divided by the old count, using 1 as the denominator for an empty baseline. If a join increases the count from 100 to 103, check for duplicate matches. Setting `row_count_pct = 0.03` allows that change. A limit of 0.02 fails it.
- **NULL rate** (`null_rate`) measures the absolute difference in the fraction of all rows with a missing value. Going from 2% to 5% is 3 percentage points, shown as `+3 pp`. Set `null_rate_delta = 0.03` to allow that change. If missing values were unexpected, check for unmatched rows in a left join.
- **Nonfinite rate** (`nonfinite_rate`) uses the same calculation for NaN and positive or negative infinity in floating-point and decimal columns. NULLs are counted separately. If a division produces infinity in 2 of 1,000 previously finite rows, the rate rises by 0.002. Setting `nonfinite_rate_delta = 0.001` flags that change.

All three checks trigger only **above** their limits. The default tolerance is zero. `nonfinite_rate_delta` inherits `null_rate_delta` unless set separately.

## Numeric and categorical drift

**Numeric drift** (`numeric_drift`) checks the minimum, maximum, and arithmetic mean of finite values after rounding each statistic to `float_decimals` places. Any change triggers the check. It also checks the Population Stability Index (PSI). Raising the PSI threshold alone cannot allow a changed mean. Standard deviation describes spread and is reported for context.

For example, adding 1 to every order amount moves the mean from 16.89 to 17.89 in the [Jaffle Shop example](../examples/README.md#reproduce-the-readme-failure). The row count and standard deviation stay the same, but the mean change triggers `numeric_drift`. The default rounding is `float_decimals = 6`.

For numeric PSI, sameout divides the old distribution into up to ten quantile buckets and uses those boundaries for both queries. Repeated boundaries collapse. A constant baseline gets two groups, equal to the old value and different from it. Without a finite baseline there are no numeric buckets. Changes inside a bucket can be invisible to the distribution scores.

**Categorical drift** (`categorical_drift`) compares the shares of the most frequent old values (`topk`, default 20), pooling the rest into an other bucket. It applies to text, booleans, temporal values and other nonnumeric columns. A rare category can change without moving the pooled total. The check triggers when either PSI or Jensen-Shannon divergence reaches its threshold.

| Score | What it tells you | Default trigger |
| --- | --- | --- |
| Population Stability Index (`psi`) | Compares the share in each bucket across versions. Large relative changes, especially a category appearing or disappearing, raise the score. | At least 0.1. Override with `numeric_psi` or `categorical_psi`. |
| Jensen-Shannon divergence (`js`) | Measures how far each category distribution is from their midpoint, then averages those distances. Zero means matching shares. | At least 0.1 for categorical columns. |

Both scores use natural logarithms and a minimum bucket share of 0.000001 to handle empty buckets. Neither score is a percentage or a probability.

### Reading PSI and JS together

Both queries return 1,000 orders, but the new query counts 200 fewer orders as paid. Here’s how the shares changed in the `status` column. The difference is in percentage points (pp).

| Status | Before | After | Change |
| --- | ---: | ---: | ---: |
| Paid | 80% | 60% | −20 pp |
| Refunded | 15% | 30% | +15 pp |
| Cancelled | 5% | 10% | +5 pp |

- **PSI = 0.1962** exceeds the default threshold of 0.1. The shares of refunded and cancelled orders both doubled.
- **JS = 0.0242** stays below its default threshold of 0.1. JS uses a different scale, so compare each score with its own threshold.

**Why did the check fail?** In unkeyed statistical mode, either score reaching its threshold triggers `categorical_drift`. The row count passes, but PSI triggers the finding. In strict mode, the changed rows alone decide the verdict.

If this shift was unexpected, inspect the SQL that assigns order statuses. If it was intentional, compare the counts with the business rule. The scores alone cannot tell you whether the change is correct.

To allow the example distribution shift for `orders.sql` alone, use the following settings without a key. PSI must stay below 0.20 and JS below 0.10. A score exactly at either limit still triggers the check.

```toml
[models.orders]
mode = "statistical"
categorical_psi = 0.20
js = 0.10
```

## Diagnostic metrics

- **Binned Kolmogorov-Smirnov distance** (`ks`) is the largest absolute gap in cumulative shares across numeric bucket boundaries. If 70% of old values and 50% of new values fall at or below one boundary, the distance is at least 0.20.
- **Approximate KS p-value** (`ks_pvalue`) estimates how surprising that gap would be for independent samples from the same distribution. Binning, tied values and comparing two queries on the same underlying records limit this interpretation. A large p-value does not establish equality.
- **Benjamini-Hochberg adjustment** (`ks_pvalue_bh`) accounts for looking at multiple numeric columns together. It helps prioritize unusually small p-values when scanning many columns. Neither p-value affects the verdict. The `alpha` setting does not change it.
- **Distinct count** records how many different non-NULL values each column contains. A sudden drop may indicate a transformation that merged values.
- **Fan-out** (`fanout`) highlights an increase in duplicate key groups or in the maximum rows per key. **Key groups** (`key_groups`) highlights any change in the number of distinct key tuples, including tuples with NULLs. A join can duplicate one key and lose another while preserving total row count.

### Reading the diagnostics

Suppose two queries each return 100 rows and the largest cumulative gap is 0.20. sameout reports an approximate KS p-value of 0.0314. If the other two numeric columns have p-values of 0.45 and 0.90, the adjusted value for the first column is 0.0941. These scores help decide which column to investigate. They have no pass/fail threshold.

For a join example, suppose order IDs change from `[1, 2, 3]` to `[1, 1, 3]`. The row count stays at three, but distinct IDs fall from three to two. With `key = "order_id"`, both `fanout` and `key_groups` explain the mismatch. Each defaults to `"info"`. Set either to `"off"` under `[checks]` to hide the note. The keyed comparison still fails. Distinct counts and standard deviation have no separate settings.

## How the check works

1. The parser accepts one `SELECT` / `WITH` statement. DDL/DML and multi-statement files are refused with exit 3. `NOW`, `CURRENT_TIMESTAMP`, `RANDOM`, `UUID`, and similar functions are `unverified` unless `allow_nondeterministic = true`.
2. Stage 1 groups normalized rows in SQL and compares how often each occurs. It also reports counts and order-independent checksums.
3. Stage 2 computes optional key fan-out and per-column profile, including baseline quantile edges.
4. Stage 3 reports numeric PSI and binned KS, Benjamini-Hochberg adjusted KS p-values, and top-K categorical PSI / Jensen-Shannon drift.

With `--key order_id`, each order must retain the same rows after rounding floating-point and decimal values to `float_decimals` places (default 6). Key values match exactly. Row order is irrelevant, duplicate counts matter, and NULL keys form one group. Swapping amounts between orders exits 1 even when every column has the same distribution. Drift and fan-out findings are diagnostic in this mode. A missing CLI or model-specific key column exits 2. A global key applies only if all its columns exist on both sides.

Without a key, **strict mode is the default**. Every normalized row must occur the same number of times on both sides. A mismatch exits 1 even if every distribution matches. In statistical mode, different rows can pass as `equivalent` when all blocking profile checks pass. Use strict mode whenever individual rows matter.

Raw warehouse result rows are never fetched into Python.

[Configure thresholds and actions](configuration.md)
