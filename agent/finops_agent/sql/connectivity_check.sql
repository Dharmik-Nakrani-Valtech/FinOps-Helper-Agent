SELECT currency
FROM `{table}`
WHERE usage_start_time >= @start_ts
  AND usage_start_time < @end_ts
LIMIT 1
