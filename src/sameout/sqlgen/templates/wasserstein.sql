SELECT 'numeric' AS kind, {label} AS column_name, 'wasserstein_1' AS metric,
       {distance} AS value
FROM (
  SELECT COALESCE(LEAD(x) OVER (ORDER BY x) - x, 0) AS width,
         SUM(a) OVER (ORDER BY x ROWS UNBOUNDED PRECEDING) AS cum_a,
         SUM(b) OVER (ORDER BY x ROWS UNBOUNDED PRECEDING) AS cum_b,
         SUM(a) OVER () AS total_a, SUM(b) OVER () AS total_b
  FROM (
    SELECT x, SUM(a) AS a, SUM(b) AS b FROM (
      SELECT {x} AS x, 1 AS a, 0 AS b FROM sameout_old WHERE {finite}
      UNION ALL
      SELECT {x} AS x, 0 AS a, 1 AS b FROM sameout_new WHERE {finite}
    ) observations GROUP BY x
  ) support_points
) intervals
