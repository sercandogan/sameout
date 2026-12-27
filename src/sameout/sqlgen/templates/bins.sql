SELECT spine.bin AS bin,
       COALESCE(o.cnt, 0) AS n_old, COALESCE(n.cnt, 0) AS n_new,
       SUM(COALESCE(o.cnt, 0)) OVER () AS tot_old,
       SUM(COALESCE(n.cnt, 0)) OVER () AS tot_new
FROM ({spine}) spine
LEFT JOIN (
  SELECT {bucket} AS bin, COUNT(*) AS cnt FROM sameout_old WHERE {finite} GROUP BY 1
) o ON o.bin = spine.bin
LEFT JOIN (
  SELECT {bucket} AS bin, COUNT(*) AS cnt FROM sameout_new WHERE {finite} GROUP BY 1
) n ON n.bin = spine.bin
