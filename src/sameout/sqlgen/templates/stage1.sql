{inputs},
sameout_old_enc AS (
  SELECT {key_col}{old_enc} AS enc FROM sameout_old
),
sameout_new_enc AS (
  SELECT {key_col}{new_enc} AS enc FROM sameout_new
),
sameout_old_h AS (
  SELECT {h1} AS h1, {h2} AS h2 FROM sameout_old_enc
),
sameout_new_h AS (
  SELECT {h1} AS h1, {h2} AS h2 FROM sameout_new_enc
),
sameout_differences AS (
  SELECT SUM(delta) AS excess FROM (
    SELECT {grouping}, 1 AS delta FROM sameout_old_enc
    UNION ALL
    SELECT {grouping}, -1 AS delta FROM sameout_new_enc
  ) combined
  GROUP BY {grouping}
  HAVING SUM(delta) <> 0
)
SELECT differences.*, old_hashes.*, new_hashes.*
FROM (
  SELECT COUNT(*) AS {metric},
    COALESCE(SUM(CASE WHEN excess > 0 THEN excess ELSE 0 END), 0) AS old_only,
    COALESCE(SUM(CASE WHEN excess < 0 THEN -excess ELSE 0 END), 0) AS new_only
  FROM sameout_differences
) differences
CROSS JOIN ({old_checksum}) old_hashes
CROSS JOIN ({new_checksum}) new_hashes
