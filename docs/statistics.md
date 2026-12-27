# Reading the statistics

Run `sameout check --help` or `sameout query --help` for a short guide. Use `--format json` for scores and per-column profiles. Identical results stop at Stage 1, so you only see distribution metrics when rows differ.

## What a pass means

The default balanced preset checks aggregate differences. Swapping amounts between orders can preserve every column distribution. Check `rows.old_only` and `rows.new_only` in JSON to see how many normalized copies failed to match, even on a pass. These counts come from warehouse grouping. They do not distinguish updates from independent additions and removals.

Use `--mode strict` for normalized row equality or `--key order_id` for exact comparison per key. Statistical findings then explain the change without overriding the row verdict.

## Counts and rates

Balanced allows a relative row-count change of 0.5% against the baseline and a change of 0.5 percentage points in each column’s NULL and nonfinite rates. The tight and loose presets use 0.1% and 2% respectively. `ignore_drift` keeps these checks active.

## Numeric and categorical drift

The numeric margin is the configured tolerance multiplied by the larger absolute value of the two means, with a floor of 1e-12 on that reference. The same calculation applies independently to totals. An observed change beyond the margin fails even if the sample is small. Changes to the minimum and maximum are reported for context.

### How much evidence supports a pass?

For unkeyed statistical checks with at least 100 finite observations per side, sameout uses a normal approximation for two one-sided tests (TOST). At 5% per test, the matching two-sided interval has 90% coverage. An interval wholly inside the margin supports equivalence. An interval wholly beyond either boundary indicates drift. Overlap with a boundary is inconclusive. An observed change beyond the configured business limit still fails the gate, even when the inference itself is inconclusive.

With fewer observations or missing standard deviations, a nonzero change within tolerance is inconclusive. An unsampled comparison can accept exactly equal observed means or totals directly. JSON records this as `method = "observed"` and `reason = "equal_observed_values"`. The small-sample shortcut does not apply to a partial sample. Identical normalized rows still pass at Stage 1.

The unkeyed approximation treats the two sides as independent. Shared source records and clustered samples can violate that assumption. Use a key to compare the same entities directly. See `equiv_detail.mean` and `equiv_detail.sum` for finite counts, margins, interval levels and reasons when a test was skipped.

### How much did individual records change?

With a key, the row comparison decides the verdict. For each numeric measure, sameout groups both sides by the complete key in SQL. A pair needs exactly one row on each side, a non-NULL key and two finite values. Duplicate, missing, NULL-key and unusable groups contribute once to `paired.excluded_groups`. They still participate in the exact row comparison.

- `paired.compared` includes unchanged pairs. `changed` counts increases plus decreases.
- `mean_delta` averages new minus old. `mean_absolute_delta` averages the magnitude of the change, including zeros. The largest decrease is signed.
- At 100 or more unsampled pairs, a descriptive 95% normal interval uses the standard deviation of **within-pair changes** divided by the square root of the pair count. This assumes independent key groups. The interval never overrides a keyed mismatch.

### Did the distribution move?

Each numeric column reports `quantiles.p50`, `quantiles.p95` and `quantiles.p99` with old and new values and a signed delta when both are available. These are continuous percentiles for DuckDB, PostgreSQL and Snowflake. BigQuery SQL uses approximate percentiles. Text highlights changes.

For numeric measures, `wasserstein_1` is the area between the two empirical cumulative distribution functions. Warehouse SQL sorts distinct finite values and sums each interval width times the absolute difference in cumulative shares. This works with unequal counts and ties, without a histogram approximation. A uniform increase of 5 gives distance 5. Reassigning the same values to different IDs gives distance 0. No distance is reported if either side lacks finite values.

These diagnostics use the scoped values before row rounding. Percentiles and distances use floating-point reporting precision. They require no new configuration and do not add thresholds. Sorting distinct values can be expensive on high-cardinality measures. Identical results skip the diagnostic stages entirely.

### Distribution limits

For numeric PSI, sameout divides the old distribution into up to ten quantile buckets and uses those boundaries for both queries. Repeated boundaries collapse. A constant baseline gets two groups, equal to the old value and different from it. Without a finite baseline there are no numeric buckets. Changes inside a bucket can be invisible to the distribution scores.

**Categorical drift** (`categorical_drift`) compares the shares of the most frequent old values (`topk`, default 20), pooling the rest into an other bucket. It applies to text, booleans, temporal values and other nonnumeric columns. A rare category can change without moving the pooled total. The check triggers when either PSI or Jensen-Shannon divergence reaches its threshold.

| Score | What it tells you | Default trigger |
| --- | --- | --- |
| Population Stability Index (`psi`) | Compares the share in each bucket across versions. Large relative changes, especially a category appearing or disappearing, raise the score. | At least 0.04 under balanced. |
| Jensen-Shannon divergence (`js`) | Measures how far each category distribution is from their midpoint, then averages those distances. Zero means matching shares. | At least 0.03 under balanced. |

Both scores use natural logarithms and a minimum bucket share of 0.000001 to handle empty buckets. Neither score is a percentage or a probability.

### Reading PSI and JS together

Both queries return 1,000 orders, but the new query counts 200 fewer orders as paid. Here’s how the shares changed in the `status` column. The difference is in percentage points (pp).

| Status | Before | After | Change |
| --- | ---: | ---: | ---: |
| Paid | 80% | 60% | −20 pp |
| Refunded | 15% | 30% | +15 pp |
| Cancelled | 5% | 10% | +5 pp |

- **PSI = 0.1962** exceeds the balanced threshold of 0.04. The shares of refunded and cancelled orders both doubled.
- **JS = 0.0242** stays below the balanced threshold of 0.03. JS uses a different scale, so compare each score with its own threshold.

**Why did the check fail?** In unkeyed statistical mode, either score reaching its threshold triggers `categorical_drift`. The row count passes, but PSI triggers the finding. In strict mode, the changed rows alone decide the verdict.

If this shift was unexpected, inspect the SQL that assigns order statuses. If it was intentional, compare the counts with the business rule. The scores alone cannot tell you whether the change is correct.

The largest category share gap is the biggest absolute difference between corresponding bucket shares, including the pooled other bucket. The example above has a 20 percentage point gap. JSON reports this as `max_category_share_delta = 0.2`.

## Distribution metrics and diagnostics

- **Binned Kolmogorov-Smirnov distance** (`ks`) is the largest absolute gap in cumulative shares across numeric bucket boundaries. If 70% of old values and 50% of new values fall at or below one boundary, the distance is at least 0.20. The balanced preset fails above 0.06.
- **Approximate KS p-value** (`ks_pvalue`) estimates how surprising that gap would be for independent samples from the same distribution. Binning, tied values and comparing two queries on the same underlying records limit this interpretation. A large p-value does not establish equality.
- **Benjamini-Hochberg adjustment** (`ks_pvalue_bh`) accounts for looking at multiple numeric columns together. It helps prioritize unusually small p-values when scanning many columns. Neither p-value affects the verdict.
- **Distinct count** records how many different non-NULL values each column contains. A sudden drop may indicate a transformation that merged values.
- **Fan-out** (`fanout`) highlights an increase in duplicate key groups or in the maximum rows per key. **Key groups** (`key_groups`) highlights any change in the number of distinct key tuples, including tuples with NULLs. A join can duplicate one key and lose another while preserving total row count.

### Reading the diagnostics

Suppose two queries each return 100 rows and the largest cumulative gap is 0.20. sameout reports an approximate KS p-value of 0.0314. If the other two numeric columns have p-values of 0.45 and 0.90, the adjusted value for the first column is 0.0941. These scores help decide which column to investigate. They have no pass/fail threshold.

For a join example, suppose order IDs change from `[1, 2, 3]` to `[1, 1, 3]`. The row count stays at three, but distinct IDs fall from three to two. With `key = "order_id"`, both `fanout` and `key_groups` explain the mismatch. Both findings are informational. The keyed comparison still fails. Distinct counts and standard deviation have no separate settings.

## How the check works

1. The parser accepts one `SELECT` / `WITH` statement. DDL/DML and multi-statement files are refused with exit 3. `NOW`, `CURRENT_TIMESTAMP`, `RANDOM`, `UUID`, and similar functions are `unverified` unless `allow_nondeterministic = true`.
2. Stage 1 groups normalized rows in SQL and compares how often each occurs. It also reports counts and order-independent checksums.
3. Stage 2 computes optional key fan-out and per-column profile, including both sides’ percentiles and baseline quantile edges.
4. Stage 3 reports paired changes, Wasserstein distance, numeric PSI and binned KS, Benjamini-Hochberg adjusted KS p-values, and top-K categorical PSI / Jensen-Shannon drift.

With `--key order_id`, each order must retain the same rows after rounding floating-point and decimal values to `float_decimals` places (default 6). Key values match exactly. Row order is irrelevant, duplicate counts matter, and NULL keys form one group. Swapping amounts between orders exits 1 even when every column has the same distribution. Drift and fan-out findings are diagnostic in this mode. A missing key column from the CLI, model, or global configuration exits 2.

Without a key, the CLI defaults to the balanced statistical preset. Use `--mode strict` to require exact normalized row multiplicities regardless of aggregate similarity.

Raw warehouse result rows are never fetched into Python.

[Configure thresholds and actions](configuration.md)
