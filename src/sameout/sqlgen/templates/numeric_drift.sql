SELECT kind, column_name, metric, value FROM (
  WITH sameout_bins AS ({bins})
  {psi}
  UNION ALL
  {ks}
  UNION ALL
  SELECT 'numeric' AS kind, {label} AS column_name, metric, value FROM ({counts}) totals
) numeric_drift
