-- Closing stock per distribution centre, product and day (phase 4): the running sum of the
-- DC's movements, on every day from the pair's first movement to the latest movement day
-- (days without movements keep the previous closing stock). Read by the SCM metric view
-- scm_dc_stock_metrics; the store fact fct_inventory_stock_day stays stores only.
-- DC movements: OPENING and DC_RECEIPT (supplier goods receipt) in, DC_ISSUE (goods issue to
-- stores) out, SALE / RETURN of online orders served from the DC, and SHRINK / DAMAGE / SCRAP /
-- COUNT_ADJ. Only locations that are a distribution centre in core's dim_dc are kept.
-- No region: a DC serves several regions, so DC stock is network-level data (no ABAC row scope).
-- stock_value and scrap_cost use the current unit cost (confidential: ABAC mask).
-- scrap_units: SCRAP movements (expired goods thrown away) as positive units; they also lower closing stock.
-- *_py (the prior_year entry in tables.yml): the same DC, product and day one year earlier.
WITH moves AS (
  SELECT
    m.location_id AS dc_id,
    m.product_id,
    m.business_date,
    SUM(CASE WHEN m.movement_type IN ('OPENING', 'DC_RECEIPT') THEN m.quantity ELSE 0 END) AS units_received,
    SUM(CASE WHEN m.movement_type = 'DC_ISSUE' THEN -m.quantity ELSE 0 END) AS units_issued,
    SUM(CASE WHEN m.movement_type = 'SALE' THEN -m.quantity ELSE 0 END) AS units_sold_online,
    SUM(CASE WHEN m.movement_type = 'SCRAP' THEN -m.quantity ELSE 0 END) AS scrap_units,
    SUM(m.quantity) AS net_change
  FROM ${catalog}.${silver_schema}.inventory_stock_movements AS m
  JOIN ${catalog}.${gold_schema}.dim_dc AS d ON d.dc_id = m.location_id
  WHERE m.location_type = 'DC'
  GROUP BY m.location_id, m.product_id, m.business_date
),
latest AS (
  SELECT MAX(business_date) AS latest_date FROM moves
),
calendar AS (
  SELECT m.dc_id, m.product_id, d.business_date
  FROM (
    SELECT dc_id, product_id, MIN(business_date) AS first_date
    FROM moves
    GROUP BY dc_id, product_id
  ) AS m
  CROSS JOIN latest AS l
  LATERAL VIEW explode(sequence(m.first_date, l.latest_date, INTERVAL 1 DAY)) d AS business_date
),
daily AS (
  SELECT
    c.dc_id,
    c.product_id,
    c.business_date,
    COALESCE(m.units_received, 0) AS units_received,
    COALESCE(m.units_issued, 0) AS units_issued,
    COALESCE(m.units_sold_online, 0) AS units_sold_online,
    COALESCE(m.scrap_units, 0) AS scrap_units,
    SUM(COALESCE(m.net_change, 0)) OVER (
      PARTITION BY c.dc_id, c.product_id ORDER BY c.business_date
    ) AS closing_stock
  FROM calendar AS c
  LEFT JOIN moves AS m
    ON m.dc_id = c.dc_id AND m.product_id = c.product_id AND m.business_date = c.business_date
)
SELECT
  d.business_date,
  CAST(date_trunc('MONTH', d.business_date) AS DATE) AS month,
  d.dc_id,
  d.product_id,
  d.units_received,
  d.units_issued,
  d.units_sold_online,
  CAST(d.scrap_units AS BIGINT) AS scrap_units,
  CAST(d.closing_stock AS BIGINT) AS closing_stock,
  CAST(d.closing_stock * pr.unit_cost AS DECIMAL(32, 2)) AS stock_value,
  CAST(d.scrap_units * pr.unit_cost AS DECIMAL(32, 2)) AS scrap_cost,
  d.business_date = l.latest_date AS is_latest,
  date_trunc('MONTH', d.business_date) = date_trunc('MONTH', l.latest_date) AS is_current_month
FROM daily AS d
CROSS JOIN latest AS l
JOIN ${catalog}.${gold_schema}.dim_product AS pr ON pr.product_id = d.product_id AND pr.is_current
