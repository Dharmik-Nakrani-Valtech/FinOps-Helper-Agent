SELECT
  {group_expr} AS group_key,
  currency,
  SUM(IF(usage_start_time >= @cur_start AND usage_start_time < @cur_end,
         cost + IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) AS c), 0), 0)) AS current_cost,
  SUM(IF(usage_start_time >= @prev_start AND usage_start_time < @prev_end,
         cost + IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) AS c), 0), 0)) AS previous_cost,
  SUM(SUM(IF(usage_start_time >= @cur_start AND usage_start_time < @cur_end,
             cost + IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) AS c), 0), 0)))
    OVER (PARTITION BY currency) AS total_current,
  SUM(SUM(IF(usage_start_time >= @prev_start AND usage_start_time < @prev_end,
             cost + IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) AS c), 0), 0)))
    OVER (PARTITION BY currency) AS total_previous
FROM `{table}`
WHERE usage_start_time >= @prev_start
  AND usage_start_time < @cur_end
  AND {filter_expr} = @filter_value
  {partition_filter}
GROUP BY group_key, currency
ORDER BY ABS(current_cost - previous_cost) DESC
LIMIT @row_limit
