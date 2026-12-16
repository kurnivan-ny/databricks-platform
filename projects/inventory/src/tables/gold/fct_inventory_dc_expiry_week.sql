-- Weekly near-expiry check per distribution centre, perishable product and check date (phase
-- 13.3): units that expire within 7 and 30 days (the 30-day count includes the 7-day one), the DC
-- stock on the check day, values at current unit cost (confidential: ABAC mask) and the DC scrap in
-- the 7 days from the check day (the check day and the six days after it). Network-level data
-- like fct_inventory_dc_stock_day: no region, so no ABAC row scope. Stores: fct_inventory_expiry_week.
-- has_next_week: those 7 days are complete in the data. is_latest_check: newest check date.
-- purchase_type: OUTRIGHT or CONSIGNMENT from the product's current terms (OUTRIGHT when unknown).
-- *_py (prior_year in tables.yml): the same DC and product at the check 364 days earlier.
WITH terms AS (
  SELECT product_id, purchase_type
  FROM (
    SELECT
      product_id,
      purchase_type,
      ROW_NUMBER() OVER (PARTITION BY product_id ORDER BY valid_from DESC) AS rn
    FROM ${catalog}.${silver_schema}.inventory_product_terms
  )
  WHERE rn = 1
),
checks AS (
  SELECT location_id AS dc_id, product_id, check_date, units_expiring_7d, units_expiring_30d, earliest_expiry_date
  FROM ${catalog}.${silver_schema}.inventory_expiry_checks
  WHERE location_type = 'DC'
),
bounds AS (
  SELECT
    MAX(check_date) AS latest_check,
    (SELECT MAX(business_date) FROM ${catalog}.${gold_schema}.fct_inventory_dc_stock_day) AS latest_date
  FROM checks
)
SELECT
  c.check_date,
  CAST(date_trunc('MONTH', c.check_date) AS DATE) AS month,
  c.dc_id,
  c.product_id,
  COALESCE(t.purchase_type, 'OUTRIGHT') AS purchase_type,
  CAST(c.units_expiring_7d AS BIGINT) AS units_expiring_7d,
  CAST(c.units_expiring_30d AS BIGINT) AS units_expiring_30d,
  c.earliest_expiry_date,
  CAST(COALESCE(sd.closing_stock, 0) AS BIGINT) AS stock_units,
  CAST(c.units_expiring_7d * pr.unit_cost AS DECIMAL(32, 2)) AS stock_value_expiring_7d,
  CAST(c.units_expiring_30d * pr.unit_cost AS DECIMAL(32, 2)) AS stock_value_expiring_30d,
  CAST(COALESCE(sd.closing_stock, 0) * pr.unit_cost AS DECIMAL(32, 2)) AS stock_value_perishable,
  CAST(COALESCE(sc.scrap_units, 0) AS BIGINT) AS scrap_units_next_7d,
  date_add(c.check_date, 6) <= b.latest_date AS has_next_week,
  c.check_date = b.latest_check AS is_latest_check,
  date_trunc('MONTH', c.check_date) = date_trunc('MONTH', b.latest_check) AS is_current_month
FROM checks AS c
CROSS JOIN bounds AS b
JOIN ${catalog}.${gold_schema}.dim_dc AS d ON d.dc_id = c.dc_id
JOIN ${catalog}.${gold_schema}.dim_product AS pr ON pr.product_id = c.product_id AND pr.is_current
LEFT JOIN terms AS t ON t.product_id = c.product_id
LEFT JOIN ${catalog}.${gold_schema}.fct_inventory_dc_stock_day AS sd
  ON sd.dc_id = c.dc_id AND sd.product_id = c.product_id AND sd.business_date = c.check_date
LEFT JOIN (
  SELECT
    k.dc_id,
    k.product_id,
    k.check_date,
    SUM(l.scrap_units) AS scrap_units
  FROM checks AS k
  JOIN ${catalog}.${gold_schema}.fct_inventory_dc_stock_day AS l
    ON l.dc_id = k.dc_id AND l.product_id = k.product_id
   AND l.business_date BETWEEN k.check_date AND date_add(k.check_date, 6)
  GROUP BY k.dc_id, k.product_id, k.check_date
) AS sc ON sc.dc_id = c.dc_id AND sc.product_id = c.product_id AND sc.check_date = c.check_date
