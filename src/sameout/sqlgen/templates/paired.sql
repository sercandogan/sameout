(
SELECT {fields} FROM (
  SELECT {deltas}
  FROM (
    SELECT {projection}, 0 AS is_new, {inputs} FROM sameout_old
    UNION ALL
    SELECT {projection}, 1 AS is_new, {inputs} FROM sameout_new
  ) observations GROUP BY {aliases}
) differences
) paired_metrics
