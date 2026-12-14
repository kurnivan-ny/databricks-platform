-- Closing stock per store, product and day (stores only: DC stock stays out of store KPIs): the running sum of movements, on every day
-- from the pair's first movement to the latest movement day (days without movements keep
-- the previous closing stock). Only keys, measures and region live here: store and product
-- attributes come from core's gold.dim_store / gold.dim_product through the metric-view
-- joins. region stays on the fact because the ABAC row filter works per table.
-- stock_value uses the current unit cost (confidential: ABAC mask).
-- *_py: the same store, product and calendar day one year earlier (like-for-like; NULL
-- when the pair has no movements on that day yet, e.g. the first year of data).
WITH moves AS (
  SELECT
    location_id AS store_id,
    product_id,
    business_date,
    SUM(CASE WHEN movement_type IN ('OPENING', 'RECEIPT') THEN quantity ELSE 0 END) AS units_received,
    SUM(CASE WHEN movement_type = 'SALE' THEN -quantity ELSE 0 END) AS units_sold,
    SUM(CASE WHEN movement_type = 'RETURN' THEN quantity ELSE 0 END) AS units_returned,
    SUM(quantity) AS net_change  -- includes SHRINK, DAMAGE, SCRAP and COUNT_ADJ: they change closing stock
  FROM ${catalog}.${silver_schema}.inventory_stock_movements
  WHERE location_type = 'STORE'
  GROUP BY location_id, product_id, business_date
),
latest AS (
  SELECT MAX(business_date) AS latest_date FROM moves
),
calendar AS (
  SELECT m.store_id, m.product_id, d.business_date
  FROM (
    SELECT store_id, product_id, MIN(business_date) AS first_date
    FROM moves
    GROUP BY store_id, product_id
  ) AS m
  CROSS JOIN latest AS l
  LATERAL VIEW explode(sequence(m.first_date, l.latest_date, INTERVAL 1 DAY)) d AS business_date
),
daily AS (
  SELECT
    c.store_id,
    c.product_id,
    c.business_date,
    COALESCE(m.units_received, 0) AS units_received,
    COALESCE(m.units_sold, 0) AS units_sold,
    COALESCE(m.units_returned, 0) AS units_returned,
    SUM(COALESCE(m.net_change, 0)) OVER (
      PARTITION BY c.store_id, c.product_id ORDER BY c.business_date
    ) AS closing_stock
  FROM calendar AS c
  LEFT JOIN moves AS m
    ON m.store_id = c.store_id AND m.product_id = c.product_id
   AND m.business_date = c.business_date
)
SELECT
  d.business_date,
  CAST(date_trunc('MONTH', d.business_date) AS DATE) AS month,
  d.store_id,
  s.region,
  d.product_id,
  d.units_received,
  d.units_sold,
  d.units_returned,
  CAST(d.closing_stock AS BIGINT) AS closing_stock,
  CAST(d.closing_stock * pr.unit_cost AS DECIMAL(32, 2)) AS stock_value,
  p.units_received AS units_received_py,
  p.units_sold AS units_sold_py,
  CAST(p.closing_stock AS BIGINT) AS closing_stock_py,
  CAST(p.closing_stock * pr.unit_cost AS DECIMAL(32, 2)) AS stock_value_py,
  d.business_date = l.latest_date AS is_latest,
  date_trunc('MONTH', d.business_date) = date_trunc('MONTH', l.latest_date) AS is_current_month
FROM daily AS d
CROSS JOIN latest AS l
LEFT JOIN daily AS p
  ON p.store_id = d.store_id AND p.product_id = d.product_id
 AND p.business_date = add_months(d.business_date, -12)
JOIN ${catalog}.${gold_schema}.dim_store AS s ON s.store_id = d.store_id AND s.is_current
JOIN ${catalog}.${gold_schema}.dim_product AS pr ON pr.product_id = d.product_id AND pr.is_current
