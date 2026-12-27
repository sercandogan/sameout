SELECT 'categorical' AS kind, {label} AS column_name,
       {metric} AS metric, {count} AS value
FROM (
  SELECT {bucket} AS bucket, COUNT(*) AS cnt FROM sameout_{side} GROUP BY 1
) {side}_cat
