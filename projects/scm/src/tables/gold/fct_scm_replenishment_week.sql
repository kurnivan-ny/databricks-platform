-- Units shipped to stores for replenishment per store, product category and week (Monday) of the goods
-- issue: the supply side next to the weekly demand forecast, which the forecasting project joins on
-- (store, category, week). Only store orders with reason REPLENISH and delivery orders with a goods
-- issue; online orders from a DC are not store replenishment. Category from dim_product (current).
-- region = the store's region (ABAC row filter).
SELECT
  CAST(date_trunc('WEEK', CAST(d.gi_at AS DATE)) AS DATE) AS week_start,
  o.store_id,
  COALESCE(p.category, 'Unknown') AS category,
  s.region AS region,
  CAST(SUM(COALESCE(l.shipped_qty, 0)) AS BIGINT) AS shipped_units,
  CAST(SUM(l.ordered_qty) AS BIGINT) AS ordered_units
FROM ${catalog}.${silver_schema}.scm_delivery_orders AS d
JOIN ${catalog}.${silver_schema}.scm_store_orders AS o ON o.sto_id = d.sto_id
JOIN ${catalog}.${silver_schema}.scm_do_lines AS l ON l.do_id = d.do_id
LEFT JOIN ${catalog}.${gold_schema}.dim_product AS p ON p.product_id = l.product_id AND p.is_current
LEFT JOIN ${catalog}.${gold_schema}.dim_store AS s ON s.store_id = o.store_id AND s.is_current
WHERE o.reason = 'REPLENISH' AND d.gi_at IS NOT NULL
GROUP BY 1, 2, 3, 4
