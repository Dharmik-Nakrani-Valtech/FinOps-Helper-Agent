WITH daily AS (
  SELECT
    {group_expr} AS group_key,
    currency,
    DATE(usage_start_time, 'UTC') AS usage_day,
    SUM(cost + IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) AS c), 0)) AS net_cost
  FROM `{table}`
  WHERE usage_start_time >= @start_ts
    AND usage_start_time < @end_ts
    {partition_filter}
  GROUP BY group_key, currency, usage_day
),
ranked AS (
  SELECT group_key, currency, ROW_NUMBER() OVER (ORDER BY SUM(net_cost) DESC) AS group_rank
  FROM daily
  GROUP BY group_key, currency
)
SELECT d.group_key, d.currency, d.usage_day, d.net_cost, r.group_rank
FROM daily AS d
JOIN ranked AS r
  ON d.group_key IS NOT DISTINCT FROM r.group_key AND d.currency = r.currency
WHERE r.group_rank <= @group_limit
ORDER BY r.group_rank, d.usage_day
