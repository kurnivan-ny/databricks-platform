-- Stock health per store, product and day (phase 13.3): aged and dead stock, overstock, core-SKU
-- availability, negative stock and the sales needed for the stock-to-sales ratio. Same calendar
-- as fct_inventory_stock_day (stores only, every day from the pair's first movement), so every
-- day has a last-year row. Keys, measures and region only; attributes in gold.dim_store / dim_product.
-- days_since_sale: days since the last day with units sold (SALE movements) up to this day; a
--   pair that never sold counts from its first movement day. Aged stock = closing stock > 0 and
--   days_since_sale over 60 / 90 / 180 (the buckets are cumulative: over 180 is also over 90).
-- Overstock: days of cover above 60, i.e. closing stock / (units sold in the last 28 days / 28)
--   > 60, only when the pair has 28 days of history and sold in them (a pair with no sales in
--   28 days is dead stock: see aged). The 60 days are a placeholder threshold. overstock_units =
--   the closing stock of such a store-product-day (not only the part above the threshold).
-- is_core_sku: per store and category the best sellers that together make 80 % of the units sold
--   in the 90 days up to the latest day (the product that crosses 80 % included). One flag per
--   store and product: it does not change over time, so older days use today's core range.
-- Value = units x current unit cost (confidential: ABAC mask). sales_cost = units sold x current
--   unit cost, the same basis as stock_value (stock-to-sales ratio).
-- purchase_type: OUTRIGHT or CONSIGNMENT from the product's current terms (OUTRIGHT when unknown).
-- *_py (prior_year in tables.yml): the same store, product and calendar day one year earlier.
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
latest AS (
  SELECT MAX(business_date) AS latest_date FROM ${catalog}.${gold_schema}.fct_inventory_stock_day
),
sales90 AS (
  SELECT sd.store_id, sd.product_id, pr.category, SUM(sd.units_sold) AS units_90d
  FROM ${catalog}.${gold_schema}.fct_inventory_stock_day AS sd
  JOIN ${catalog}.${gold_schema}.dim_product AS pr ON pr.product_id = sd.product_id AND pr.is_current
  CROSS JOIN latest AS l
  WHERE sd.business_date > date_sub(l.latest_date, 90)
  GROUP BY sd.store_id, sd.product_id, pr.category
),
ranked AS (
  SELECT
    store_id,
    product_id,
    units_90d,
    SUM(units_90d) OVER (
      PARTITION BY store_id, category ORDER BY units_90d DESC, product_id
      ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
    ) AS units_before,
    SUM(units_90d) OVER (PARTITION BY store_id, category) AS units_category
  FROM sales90
),
core AS (
  SELECT store_id, product_id
  FROM ranked
  WHERE units_90d > 0 AND COALESCE(units_before, 0) * 5 < units_category * 4
),
daily AS (
  SELECT
    sd.*,
    MAX(CASE WHEN sd.units_sold > 0 THEN sd.business_date END) OVER (
      PARTITION BY sd.store_id, sd.product_id ORDER BY sd.business_date
      ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
    ) AS last_sale_date,
    MIN(sd.business_date) OVER (PARTITION BY sd.store_id, sd.product_id) AS first_date,
    SUM(sd.units_sold) OVER (
      PARTITION BY sd.store_id, sd.product_id ORDER BY sd.business_date
      ROWS BETWEEN 27 PRECEDING AND CURRENT ROW
    ) AS units_sold_28d,
    COUNT(1) OVER (
      PARTITION BY sd.store_id, sd.product_id ORDER BY sd.business_date
      ROWS BETWEEN 27 PRECEDING AND CURRENT ROW
    ) AS window_days
  FROM ${catalog}.${gold_schema}.fct_inventory_stock_day AS sd
),
flagged AS (
  SELECT
    d.*,
    datediff(d.business_date, COALESCE(d.last_sale_date, d.first_date)) AS days_since_sale,
    d.closing_stock > 0 AS has_stock,
    d.closing_stock > 0 AND d.window_days = 28 AND d.units_sold_28d > 0
      AND d.closing_stock * 28 > 60 * d.units_sold_28d AS is_overstock
  FROM daily AS d
)
SELECT
  f.business_date,
  f.month,
  f.store_id,
  f.region,
  f.product_id,
  COALESCE(t.purchase_type, 'OUTRIGHT') AS purchase_type,
  c.product_id IS NOT NULL AS is_core_sku,
  f.has_stock AS is_in_stock,
  f.closing_stock,
  f.stock_value,
  f.units_sold,
  CAST(f.units_sold * pr.unit_cost AS DECIMAL(32, 2)) AS sales_cost,
  CAST(f.days_since_sale AS INT) AS days_since_sale,
  CAST(CASE WHEN f.has_stock AND f.days_since_sale > 60 THEN f.closing_stock ELSE 0 END AS BIGINT) AS aged_units_60,
  CAST(CASE WHEN f.has_stock AND f.days_since_sale > 90 THEN f.closing_stock ELSE 0 END AS BIGINT) AS aged_units_90,
  CAST(CASE WHEN f.has_stock AND f.days_since_sale > 180 THEN f.closing_stock ELSE 0 END AS BIGINT) AS aged_units_180,
  CAST(CASE WHEN f.has_stock AND f.days_since_sale > 60 THEN f.stock_value ELSE 0 END AS DECIMAL(32, 2)) AS stock_value_aged_60,
  CAST(CASE WHEN f.has_stock AND f.days_since_sale > 90 THEN f.stock_value ELSE 0 END AS DECIMAL(32, 2)) AS stock_value_aged_90,
  CAST(CASE WHEN f.has_stock AND f.days_since_sale > 180 THEN f.stock_value ELSE 0 END AS DECIMAL(32, 2)) AS stock_value_aged_180,
  CAST(CASE WHEN f.is_overstock THEN f.closing_stock ELSE 0 END AS BIGINT) AS overstock_units,
  CAST(CASE WHEN f.is_overstock THEN f.stock_value ELSE 0 END AS DECIMAL(32, 2)) AS stock_value_overstock,
  f.is_latest,
  f.is_current_month
FROM flagged AS f
JOIN ${catalog}.${gold_schema}.dim_product AS pr ON pr.product_id = f.product_id AND pr.is_current
LEFT JOIN terms AS t ON t.product_id = f.product_id
LEFT JOIN core AS c ON c.store_id = f.store_id AND c.product_id = f.product_id
