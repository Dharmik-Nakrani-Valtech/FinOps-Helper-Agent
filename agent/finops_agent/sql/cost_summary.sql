SELECT
  {group_expr} AS group_key,
  currency,
  SUM(cost) AS gross_cost,
  SUM(IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) AS c), 0)) AS credits_total,
  SUM(cost) + SUM(IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) AS c), 0)) AS net_cost
FROM `{table}`
WHERE usage_start_time >= @start_ts
  AND usage_start_time < @end_ts
  {partition_filter}
GROUP BY group_key, currency
ORDER BY net_cost DESC
LIMIT @row_limit
