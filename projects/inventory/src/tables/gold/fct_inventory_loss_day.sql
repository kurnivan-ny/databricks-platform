-- Loss prevention and availability per store, product and day (phase 8): shrink, damage, scrap
-- (phase 12) and count adjustments, cycle counts, lost sales from stockouts and on-shelf availability.
-- One row for EVERY store-product-day of fct_inventory_stock_day (same calendar, zero-filled),
-- so each day has a last-year row. Keys, measures and region only; attributes in
-- gold.dim_store / dim_product.
-- Shrink, damage and scrap: SHRINK / DAMAGE / SCRAP stock movements of stores, as positive units.
-- Scrap = expired goods thrown away (perishable products only); DC scrap is in
-- fct_inventory_dc_stock_day. received_units = RECEIPT movements (supplier deliveries via the DC;
-- opening stock excluded), the base of the scrap rate of perishables. COUNT_ADJ
-- is signed (negative = units missing at a count). Cost = units x current unit cost
-- (confidential: ABAC mask); retail = units x current list price (unit_price).
-- Counts: one row per counted line (count_lines 0 or 1); matched = counted equals system.
-- Lost sales: the source's lost_units per selling store; lost_value at the shelf price of that
-- day (gross sales / units of the day), else the current list price. Lost units booked to the
-- online store S900 (orders shipped from a DC) are not store stockouts and are not in this fact.
-- sold_units = units sold booked to the store in ALL channels (so demand = sold + lost uses the
-- same basis as lost_sales); net_sales = STORE channel only (the denominator of shrink % of
-- sales, as in the store KPIs of the sales project).
-- is_perishable: the product has a shelf life (dim_product, current version); the scrap rate and the
-- scrap check use it.
-- is_in_stock: closing stock > 0 (on-shelf availability = share of store-product-days in stock).
-- purchase_type (phase 13.3): OUTRIGHT or CONSIGNMENT from the product's current terms (OUTRIGHT when
-- unknown); splits shrink and scrap between own stock and the supplier's consignment stock.
-- *_py (prior_year in tables.yml): same store, product and WEEKDAY one year earlier (364 days),
-- so weekly counts line up with last year's count day; NULL when there is no row then.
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
spine AS (
  SELECT
    business_date,
    month,
    store_id,
    region,
    product_id,
    closing_stock > 0 AS is_in_stock,
    is_latest,
    is_current_month
  FROM ${catalog}.${gold_schema}.fct_inventory_stock_day
),
adjustments AS (
  SELECT
    location_id AS store_id,
    product_id,
    business_date,
    SUM(CASE WHEN movement_type = 'SHRINK' THEN -quantity ELSE 0 END) AS shrink_units,
    SUM(CASE WHEN movement_type = 'DAMAGE' THEN -quantity ELSE 0 END) AS damage_units,
    SUM(CASE WHEN movement_type = 'SCRAP' THEN -quantity ELSE 0 END) AS scrap_units,
    SUM(CASE WHEN movement_type = 'COUNT_ADJ' THEN quantity ELSE 0 END) AS count_adj_units,
    SUM(CASE WHEN movement_type = 'RECEIPT' THEN quantity ELSE 0 END) AS received_units
  FROM ${catalog}.${silver_schema}.inventory_stock_movements
  WHERE location_type = 'STORE' AND movement_type IN ('SHRINK', 'DAMAGE', 'SCRAP', 'COUNT_ADJ', 'RECEIPT')
  GROUP BY location_id, product_id, business_date
),
counts AS (
  SELECT
    location_id AS store_id,
    product_id,
    count_date AS business_date,
    COUNT(1) AS count_lines,
    SUM(CASE WHEN counted_qty = system_qty THEN 1 ELSE 0 END) AS count_matched_lines,
    SUM(abs(difference)) AS count_abs_diff_units
  FROM ${catalog}.${silver_schema}.inventory_stock_counts
  WHERE location_type = 'STORE'
  GROUP BY location_id, product_id, count_date
),
lost AS (
  SELECT store_id, product_id, business_date, SUM(lost_units) AS lost_units
  FROM ${catalog}.${silver_schema}.inventory_lost_sales
  GROUP BY store_id, product_id, business_date
),
sold AS (
  SELECT
    store_id,
    product_id,
    business_date,
    SUM(units_sold) AS sold_units,
    SUM(gross_sales) AS gross_sales,
    SUM(CASE WHEN channel = 'STORE' THEN net_sales ELSE 0 END) AS net_sales
  FROM ${catalog}.${gold_schema}.fct_sales_product_day
  GROUP BY store_id, product_id, business_date
)
SELECT
  sp.business_date,
  sp.month,
  sp.store_id,
  sp.region,
  sp.product_id,
  sp.is_in_stock,
  pr.is_perishable,
  COALESCE(t.purchase_type, 'OUTRIGHT') AS purchase_type,
  CAST(COALESCE(a.shrink_units, 0) AS BIGINT) AS shrink_units,
  CAST(COALESCE(a.damage_units, 0) AS BIGINT) AS damage_units,
  CAST(COALESCE(a.scrap_units, 0) AS BIGINT) AS scrap_units,
  CAST(COALESCE(a.count_adj_units, 0) AS BIGINT) AS count_adj_units,
  CAST(COALESCE(a.received_units, 0) AS BIGINT) AS received_units,
  CAST(COALESCE(a.shrink_units, 0) * pr.unit_cost AS DECIMAL(32, 2)) AS shrink_cost,
  CAST(COALESCE(a.damage_units, 0) * pr.unit_cost AS DECIMAL(32, 2)) AS damage_cost,
  CAST(COALESCE(a.scrap_units, 0) * pr.unit_cost AS DECIMAL(32, 2)) AS scrap_cost,
  CAST(COALESCE(a.count_adj_units, 0) * pr.unit_cost AS DECIMAL(32, 2)) AS count_adj_cost,
  CAST(COALESCE(a.shrink_units, 0) * pr.unit_price AS DECIMAL(32, 2)) AS shrink_retail,
  CAST(COALESCE(a.damage_units, 0) * pr.unit_price AS DECIMAL(32, 2)) AS damage_retail,
  CAST(COALESCE(a.scrap_units, 0) * pr.unit_price AS DECIMAL(32, 2)) AS scrap_retail,
  CAST(COALESCE(a.count_adj_units, 0) * pr.unit_price AS DECIMAL(32, 2)) AS count_adj_retail,
  CAST(COALESCE(c.count_lines, 0) AS BIGINT) AS count_lines,
  CAST(COALESCE(c.count_matched_lines, 0) AS BIGINT) AS count_matched_lines,
  CAST(COALESCE(c.count_abs_diff_units, 0) AS BIGINT) AS count_abs_diff_units,
  CAST(COALESCE(l.lost_units, 0) AS BIGINT) AS lost_units,
  CAST(
    COALESCE(l.lost_units, 0) * COALESCE(s.gross_sales / NULLIF(s.sold_units, 0), pr.unit_price)
    AS DECIMAL(32, 2)
  ) AS lost_value,
  CAST(COALESCE(s.sold_units, 0) AS BIGINT) AS sold_units,
  CAST(COALESCE(s.net_sales, 0) AS DECIMAL(32, 2)) AS net_sales,
  sp.is_latest,
  sp.is_current_month
FROM spine AS sp
JOIN ${catalog}.${gold_schema}.dim_product AS pr ON pr.product_id = sp.product_id AND pr.is_current
LEFT JOIN terms AS t ON t.product_id = sp.product_id
LEFT JOIN adjustments AS a
  ON a.store_id = sp.store_id AND a.product_id = sp.product_id AND a.business_date = sp.business_date
LEFT JOIN counts AS c
  ON c.store_id = sp.store_id AND c.product_id = sp.product_id AND c.business_date = sp.business_date
LEFT JOIN lost AS l
  ON l.store_id = sp.store_id AND l.product_id = sp.product_id AND l.business_date = sp.business_date
LEFT JOIN sold AS s
  ON s.store_id = sp.store_id AND s.product_id = sp.product_id AND s.business_date = sp.business_date
