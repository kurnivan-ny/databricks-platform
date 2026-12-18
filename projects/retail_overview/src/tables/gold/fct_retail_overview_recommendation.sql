-- Recommendations (phase 10): what to order and what to mark down, from the latest data. One row per
-- recommendation, rebuilt on every run. Three types:
--   REPLENISH            store x product category: the forecast demand for next week (forecasting,
--                        latest run, 1 week ahead, STORE channel) minus the stock on hand (inventory,
--                        latest day) minus the units already on order. suggested_units = that gap
--                        rounded up, never below 0 (a plain "one week of cover" rule; safety stock
--                        is not modelled).
--                        Open orders exist per store, not per category (scm fct_scm_outbound_day:
--                        ordered units not yet issued by the DC), so a store's open units are spread
--                        over its categories in proportion to their forecast: an approximation.
--   MARKDOWN_DEAD_STOCK  store x product with stock that has not sold for over 90 days (inventory
--                        fct_inventory_health_day, latest day): units and value at cost of that aged
--                        stock; suggested discount 30 % beyond 90 days, 50 % beyond 180 days.
--   MARKDOWN_NEAR_EXPIRY store x perishable product expiring within 7 days (inventory
--                        fct_inventory_expiry_week, latest weekly check): 40 % off; if nothing expires
--                        within 7 days but stock does within 30 days, 20 % off. days_to_expiry is the
--                        earliest expiry date minus the check date.
-- The discount bands are placeholders (they are not prices: merchandising decides). Value columns are at
-- cost and confidential. recommendation_key is unique (type, store, category, product).
WITH latest AS (
  SELECT
    (SELECT MAX(business_date) FROM ${catalog}.${gold_schema}.fct_inventory_stock_day) AS stock_date
),
forecast AS (
  SELECT store_id, region, category, SUM(forecast_units) AS forecast_units
  FROM ${catalog}.${gold_schema}.fct_forecasting_week
  WHERE is_latest_run AND horizon_weeks = 1 AND channel = 'STORE'
  GROUP BY store_id, region, category
),
stock AS (
  SELECT
    s.store_id,
    COALESCE(p.category, 'Unknown') AS category,
    SUM(GREATEST(s.closing_stock, 0)) AS stock_units
  FROM ${catalog}.${gold_schema}.fct_inventory_stock_day AS s
  LEFT JOIN ${catalog}.${gold_schema}.dim_product AS p ON p.product_id = s.product_id AND p.is_current
  WHERE s.is_latest
  GROUP BY s.store_id, COALESCE(p.category, 'Unknown')
),
open_orders AS (
  SELECT store_id, SUM(outstanding_qty) AS open_units
  FROM ${catalog}.${gold_schema}.fct_scm_outbound_day
  GROUP BY store_id
),
replenish AS (
  SELECT
    f.store_id,
    f.region,
    f.category,
    f.forecast_units,
    COALESCE(s.stock_units, 0) AS stock_units,
    COALESCE(o.open_units, 0) * f.forecast_units
      / NULLIF(SUM(f.forecast_units) OVER (PARTITION BY f.store_id), 0) AS open_order_units
  FROM forecast AS f
  LEFT JOIN stock AS s ON s.store_id = f.store_id AND s.category = f.category
  LEFT JOIN open_orders AS o ON o.store_id = f.store_id
),
dead AS (
  SELECT
    h.store_id,
    h.region,
    h.product_id,
    COALESCE(p.category, 'Unknown') AS category,
    h.aged_units_90 AS units,
    h.days_since_sale,
    h.stock_value_aged_90 AS stock_value_at_cost
  FROM ${catalog}.${gold_schema}.fct_inventory_health_day AS h
  LEFT JOIN ${catalog}.${gold_schema}.dim_product AS p ON p.product_id = h.product_id AND p.is_current
  WHERE h.is_latest AND h.aged_units_90 > 0
),
expiring AS (
  SELECT
    e.store_id,
    e.region,
    e.product_id,
    COALESCE(p.category, 'Unknown') AS category,
    CASE WHEN e.units_expiring_7d > 0 THEN e.units_expiring_7d ELSE e.units_expiring_30d END AS units,
    CASE WHEN e.units_expiring_7d > 0 THEN 0.40 ELSE 0.20 END AS discount_pct,
    datediff(e.earliest_expiry_date, e.check_date) AS days_to_expiry,
    CASE WHEN e.units_expiring_7d > 0 THEN e.stock_value_expiring_7d ELSE e.stock_value_expiring_30d END
      AS stock_value_at_cost
  FROM ${catalog}.${gold_schema}.fct_inventory_expiry_week AS e
  LEFT JOIN ${catalog}.${gold_schema}.dim_product AS p ON p.product_id = e.product_id AND p.is_current
  WHERE e.is_latest_check AND e.units_expiring_30d > 0
)
SELECT
  concat_ws('|', 'REPLENISH', store_id, category, '-') AS recommendation_key,
  'REPLENISH' AS recommendation_type,
  l.stock_date AS as_of_date,
  store_id,
  region,
  category,
  CAST(NULL AS STRING) AS product_id,
  CAST(forecast_units AS DOUBLE) AS forecast_units,
  CAST(stock_units AS DOUBLE) AS stock_units,
  CAST(open_order_units AS DOUBLE) AS open_order_units,
  CAST(CEIL(GREATEST(forecast_units - stock_units - COALESCE(open_order_units, 0), 0)) AS BIGINT)
    AS suggested_units,
  CAST(NULL AS DOUBLE) AS discount_pct,
  CAST(NULL AS INT) AS days_since_sale,
  CAST(NULL AS INT) AS days_to_expiry,
  CAST(NULL AS DECIMAL(18, 2)) AS stock_value_at_cost
FROM replenish
CROSS JOIN latest AS l
UNION ALL
SELECT
  concat_ws('|', 'MARKDOWN_DEAD_STOCK', d.store_id, d.category, d.product_id),
  'MARKDOWN_DEAD_STOCK',
  l.stock_date,
  d.store_id,
  d.region,
  d.category,
  d.product_id,
  CAST(NULL AS DOUBLE),
  CAST(d.units AS DOUBLE),
  CAST(NULL AS DOUBLE),
  CAST(NULL AS BIGINT),
  CASE WHEN d.days_since_sale > 180 THEN 0.50 ELSE 0.30 END,
  d.days_since_sale,
  CAST(NULL AS INT),
  CAST(d.stock_value_at_cost AS DECIMAL(18, 2))
FROM dead AS d
CROSS JOIN latest AS l
UNION ALL
SELECT
  concat_ws('|', 'MARKDOWN_NEAR_EXPIRY', x.store_id, x.category, x.product_id),
  'MARKDOWN_NEAR_EXPIRY',
  l.stock_date,
  x.store_id,
  x.region,
  x.category,
  x.product_id,
  CAST(NULL AS DOUBLE),
  CAST(x.units AS DOUBLE),
  CAST(NULL AS DOUBLE),
  CAST(NULL AS BIGINT),
  CAST(x.discount_pct AS DOUBLE),
  CAST(NULL AS INT),
  CAST(x.days_to_expiry AS INT),
  CAST(x.stock_value_at_cost AS DECIMAL(18, 2))
FROM expiring AS x
CROSS JOIN latest AS l
