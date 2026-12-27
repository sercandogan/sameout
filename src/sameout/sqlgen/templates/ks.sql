SELECT 'numeric' AS kind, {label} AS column_name, 'ks' AS metric, {score} AS value
FROM (
  SELECT {old_cdf} AS cdf_old, {new_cdf} AS cdf_new FROM sameout_bins
) cumulative
