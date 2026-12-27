{inputs}
SELECT side, kind, column_name, metric, value FROM (
{metrics}
) metrics
ORDER BY side, kind, column_name, metric, value
