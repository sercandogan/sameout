SELECT 'numeric' AS kind, {label} AS column_name, 'psi' AS metric, {score} AS value
FROM (
  SELECT {old_share} AS p_old, {new_share} AS p_new FROM sameout_bins
) shares
