-- Category penetration per store, month, channel and product category (phase 13.2): in how many sale
-- receipts a category appears. Every store-month-channel has a row for every category (0 when none), so
-- receipts_total, the denominator repeated on each category row, adds up right when grouped by category.
--   receipts_with_category : sale receipts with at least one line of the category
--   receipts_total         : sale receipts of the store, month and channel (the same on every category row;
--                            sum it only when grouped by category: penetration = receipts_with_category / receipts_total)
--   units, sales_amount    : units and value (gross - discounts) of the category's lines
--   *_py                   : same store, channel, category and calendar days one year earlier (like-for-like)
-- Product categories come from the current gold.dim_product version.
WITH receipt_category AS (
  SELECT
    l.txn_id,
    l.store_id,
    l.channel,
    l.business_date,
    p.category,
    SUM(l.quantity) AS units,
    SUM(l.net_amount) AS sales_amount
  FROM ${catalog}.${silver_schema}.sales_transaction_lines AS l
  JOIN ${catalog}.${gold_schema}.dim_product AS p ON p.product_id = l.product_id AND p.is_current
  WHERE l.txn_type = 'SALE'
  GROUP BY l.txn_id, l.store_id, l.channel, l.business_date, p.category
),
category_day AS (
  SELECT
    store_id,
    channel,
    business_date,
    category,
    COUNT(*) AS receipts_with_category,
    SUM(units) AS units,
    SUM(sales_amount) AS sales_amount
  FROM receipt_category
  GROUP BY store_id, channel, business_date, category
),
receipts_day AS (
  SELECT store_id, channel, business_date, COUNT(DISTINCT txn_id) AS receipts_total
  FROM receipt_category
  GROUP BY store_id, channel, business_date
),
store_months AS (
  SELECT
    store_id,
    channel,
    CAST(DATE_TRUNC('MONTH', business_date) AS DATE) AS month,
    MAX(business_date) AS last_business_date,
    SUM(receipts_total) AS receipts_total
  FROM receipts_day
  GROUP BY store_id, channel, CAST(DATE_TRUNC('MONTH', business_date) AS DATE)
),
categories AS (
  SELECT DISTINCT category FROM ${catalog}.${gold_schema}.dim_product WHERE is_current
),
cells AS (
  SELECT m.store_id, m.channel, m.month, m.last_business_date, m.receipts_total, c.category
  FROM store_months AS m
  CROSS JOIN categories AS c
),
current_month AS (
  SELECT
    store_id,
    channel,
    category,
    CAST(DATE_TRUNC('MONTH', business_date) AS DATE) AS month,
    SUM(receipts_with_category) AS receipts_with_category,
    SUM(units) AS units,
    SUM(sales_amount) AS sales_amount
  FROM category_day
  GROUP BY store_id, channel, category, CAST(DATE_TRUNC('MONTH', business_date) AS DATE)
),
prior_year AS (
  SELECT
    x.store_id,
    x.channel,
    x.category,
    x.month,
    SUM(d.receipts_with_category) AS receipts_with_category_py
  FROM cells AS x
  JOIN category_day AS d
    ON d.store_id = x.store_id
   AND d.channel = x.channel
   AND d.category = x.category
   AND d.business_date BETWEEN ADD_MONTHS(x.month, -12) AND ADD_MONTHS(x.last_business_date, -12)
  GROUP BY x.store_id, x.channel, x.category, x.month
),
prior_receipts AS (
  SELECT
    m.store_id,
    m.channel,
    m.month,
    SUM(r.receipts_total) AS receipts_total_py
  FROM store_months AS m
  JOIN receipts_day AS r
    ON r.store_id = m.store_id
   AND r.channel = m.channel
   AND r.business_date BETWEEN ADD_MONTHS(m.month, -12) AND ADD_MONTHS(m.last_business_date, -12)
  GROUP BY m.store_id, m.channel, m.month
)
SELECT
  x.store_id,
  x.month,
  x.channel,
  x.category,
  s.region,
  COALESCE(c.receipts_with_category, 0) AS receipts_with_category,
  x.receipts_total,
  COALESCE(c.units, 0) AS units,
  COALESCE(c.sales_amount, 0) AS sales_amount,
  CASE WHEN pr.store_id IS NOT NULL THEN COALESCE(py.receipts_with_category_py, 0) END AS receipts_with_category_py,
  pr.receipts_total_py
FROM cells AS x
JOIN ${catalog}.${gold_schema}.dim_store AS s ON s.store_id = x.store_id AND s.is_current
LEFT JOIN current_month AS c
  ON c.store_id = x.store_id AND c.channel = x.channel AND c.category = x.category AND c.month = x.month
LEFT JOIN prior_year AS py
  ON py.store_id = x.store_id AND py.channel = x.channel AND py.category = x.category AND py.month = x.month
LEFT JOIN prior_receipts AS pr
  ON pr.store_id = x.store_id AND pr.channel = x.channel AND pr.month = x.month
