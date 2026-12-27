# Reading the statistics

Run `sameout check --help` or `sameout query --help` for a short guide. Use `--format json` for scores and per-column profiles. Identical results stop at Stage 1, so you only see distribution metrics when rows differ.

## What a pass means

The default balanced preset checks aggregate differences. Swapping amounts between orders can preserve every column distribution. Check `rows.old_only` and `rows.new_only` in JSON to see how many normalized copies failed to match, even on a pass. These counts come from warehouse grouping. They do not distinguish updates from independent additions and removals.

Use `--mode strict` for normalized row equality or `--key order_id` for exact comparison per key. Statistical findings then explain the change without overriding the row verdict.

## Counts and rates

Balanced allows a relative row-count change of 0.5% against the baseline and a change of 0.5 percentage points in each column’s NULL and nonfinite rates. The tight and loose presets use 0.1% and 2% respectively. `ignore_drift` keeps these checks active.

## Numeric and categorical drift

The numeric margin is the configured tolerance multiplied by the larger absolute value of the two means, with a floor of 1e-12 on that reference. The same calculation applies independently to totals. An observed change beyond the margin fails even if the sample is small. Changes to the minimum and maximum are reported for context.

For at least 100 finite observations per side, sameout uses a normal approximation for two one-sided tests of equivalence. A wide interval can make a result inconclusive. With fewer observations or missing standard deviations, the fallback compares observed values directly. See `equiv_detail` in JSON for the method and margin. A pass in this case provides no population-level guarantee.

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
