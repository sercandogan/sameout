SELECT {side} AS side, 'topk' AS kind, {label} AS column_name,
       {bucket} AS metric, {count} AS value
FROM (
  SELECT {category} AS bucket, COUNT(*) AS cnt FROM {table}
  GROUP BY {ident} ORDER BY COUNT(*) DESC, {category} ASC LIMIT {limit}
) topk_src
