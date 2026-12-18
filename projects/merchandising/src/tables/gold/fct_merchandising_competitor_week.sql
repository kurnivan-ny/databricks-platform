-- Competitor price checks per week, product and competitor (chain level: price list, no region).
--   * own_price = our LIST price in force on the check Monday (silver price history; a seasonal
--     markdown price is not the list price competitors are compared with). price_ratio = own_price /
--     competitor_price: above 1 we are dearer, below 1 cheaper. NULL when the product has no list
--     price on that Monday.
--   * weight_sales = the product's chain net sales (store channel) in the check week, Monday to
--     Sunday (the running week is partial). weighted_ratio = weight_sales x price_ratio, so the
--     sales-weighted index = SUM(weighted_ratio) / SUM(weight_sales) over checks with a ratio.
--   * is_kvi: key-value item = class A of the product's ABC ranking (fct_merchandising_product_month)
--     in the month of the check: the products that make the first 80 % of net sales.
-- *_py (last year, same product and competitor, the Monday 364 days earlier) are added by the table builder.
WITH latest AS (
  SELECT MAX(business_date) AS latest_date
  FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
),
list_prices AS (
  SELECT
    product_id,
    valid_from,
    unit_price AS list_price,
    LEAD(valid_from) OVER (PARTITION BY product_id ORDER BY valid_from) AS valid_to
  FROM ${catalog}.${silver_schema}.merchandising_price_history
  WHERE reason = 'LIST'
),
week_sales AS (
  SELECT
    product_id,
    CAST(date_trunc('WEEK', business_date) AS DATE) AS price_week,
    SUM(net_sales) AS net_sales
  FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
  GROUP BY product_id, CAST(date_trunc('WEEK', business_date) AS DATE)
)
SELECT
  c.price_week,
  CAST(date_trunc('MONTH', c.price_week) AS DATE) AS month,
  c.product_id,
  c.competitor,
  CAST(lp.list_price AS DECIMAL(12, 2)) AS own_price,
  c.competitor_price,
  CAST(lp.list_price / NULLIF(c.competitor_price, 0) AS DECIMAL(12, 6)) AS price_ratio,
  CAST(COALESCE(w.net_sales, 0) AS DECIMAL(18, 2)) AS weight_sales,
  CAST(COALESCE(w.net_sales, 0) * lp.list_price / NULLIF(c.competitor_price, 0) AS DECIMAL(24, 6)) AS weighted_ratio,
  COALESCE(pm.abc_class = 'A', FALSE) AS is_kvi,
  date_trunc('MONTH', c.price_week) = date_trunc('MONTH', l.latest_date) AS is_current_month
FROM ${catalog}.${silver_schema}.merchandising_competitor_prices AS c
CROSS JOIN latest AS l
LEFT JOIN list_prices AS lp
  ON lp.product_id = c.product_id
 AND c.price_week >= lp.valid_from
 AND (lp.valid_to IS NULL OR c.price_week < lp.valid_to)
LEFT JOIN week_sales AS w ON w.product_id = c.product_id AND w.price_week = c.price_week
LEFT JOIN ${catalog}.${gold_schema}.fct_merchandising_product_month AS pm
  ON pm.product_id = c.product_id AND pm.month = CAST(date_trunc('MONTH', c.price_week) AS DATE)
