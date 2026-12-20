-- Basket structure per store, month and channel (phase 13.2), from SALE receipts (returns are not baskets).
--   receipts                : sale receipts (the same as transactions in fct_sales_store_day, checked by a job check)
--   units, sales_amount     : units and value (gross - discounts) of the receipts' lines
--   single_item_receipts    : receipts with exactly one unit
--   multi_category_receipts : receipts with lines of two or more product categories
--   categories_in_baskets   : sum over receipts of their distinct categories (average = / receipts)
--   *_py                    : same store, channel and calendar days one year earlier (like-for-like: the current
--                             partial month against the same days last year, as in the other month facts)
-- Product categories come from the current gold.dim_product version.
WITH receipt AS (
  SELECT
    l.txn_id,
    l.store_id,
    l.channel,
    l.business_date,
    SUM(l.quantity) AS units,
    SUM(l.net_amount) AS sales_amount,
    COUNT(DISTINCT p.category) AS categories
  FROM ${catalog}.${silver_schema}.sales_transaction_lines AS l
  JOIN ${catalog}.${gold_schema}.dim_product AS p ON p.product_id = l.product_id AND p.is_current
  WHERE l.txn_type = 'SALE'
  GROUP BY l.txn_id, l.store_id, l.channel, l.business_date
),
daily AS (
  SELECT
    store_id,
    channel,
    business_date,
    COUNT(*) AS receipts,
    SUM(units) AS units,
    SUM(sales_amount) AS sales_amount,
    SUM(CASE WHEN units = 1 THEN 1 ELSE 0 END) AS single_item_receipts,
    SUM(CASE WHEN categories >= 2 THEN 1 ELSE 0 END) AS multi_category_receipts,
    SUM(categories) AS categories_in_baskets
  FROM receipt
  GROUP BY store_id, channel, business_date
),
monthly AS (
  SELECT
    store_id,
    channel,
    CAST(DATE_TRUNC('MONTH', business_date) AS DATE) AS month,
    MAX(business_date) AS last_business_date,
    SUM(receipts) AS receipts,
    SUM(units) AS units,
    SUM(sales_amount) AS sales_amount,
    SUM(single_item_receipts) AS single_item_receipts,
    SUM(multi_category_receipts) AS multi_category_receipts,
    SUM(categories_in_baskets) AS categories_in_baskets
  FROM daily
  GROUP BY store_id, channel, CAST(DATE_TRUNC('MONTH', business_date) AS DATE)
),
prior_year AS (
  SELECT
    m.store_id,
    m.channel,
    m.month,
    SUM(d.receipts) AS receipts_py,
    SUM(d.units) AS units_py,
    SUM(d.sales_amount) AS sales_amount_py,
    SUM(d.single_item_receipts) AS single_item_receipts_py,
    SUM(d.multi_category_receipts) AS multi_category_receipts_py,
    SUM(d.categories_in_baskets) AS categories_in_baskets_py
  FROM monthly AS m
  JOIN daily AS d
    ON d.store_id = m.store_id
   AND d.channel = m.channel
   AND d.business_date BETWEEN ADD_MONTHS(m.month, -12) AND ADD_MONTHS(m.last_business_date, -12)
  GROUP BY m.store_id, m.channel, m.month
)
SELECT
  f.store_id,
  f.month,
  f.channel,
  s.region,
  f.last_business_date,
  f.receipts,
  f.units,
  f.sales_amount,
  f.single_item_receipts,
  f.multi_category_receipts,
  f.categories_in_baskets,
  p.receipts_py,
  p.units_py,
  p.sales_amount_py,
  p.single_item_receipts_py,
  p.multi_category_receipts_py,
  p.categories_in_baskets_py
FROM monthly AS f
JOIN ${catalog}.${gold_schema}.dim_store AS s ON s.store_id = f.store_id AND s.is_current
LEFT JOIN prior_year AS p
  ON p.store_id = f.store_id AND p.month = f.month AND p.channel = f.channel
