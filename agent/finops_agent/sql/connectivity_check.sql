SELECT currency
FROM `{table}`
WHERE usage_start_time >= @start_ts
  AND usage_start_time < @end_ts
  {partition_filter}
LIMIT 1
