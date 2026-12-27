{inputs}
SELECT kind, column_name, metric, value FROM (
{metrics}
) drift
ORDER BY kind, column_name, metric, value
