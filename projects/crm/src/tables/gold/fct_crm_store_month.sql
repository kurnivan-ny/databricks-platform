-- Member versus total sales per selling store, month and channel (STORE or ONLINE).
-- Total sales come from the sales fact fct_sales_store_day, member sales from the member
-- receipts fct_sales_member_txn (same net sales definition), so the member share and the
-- member and non-member average transaction value use one definition of net sales.
--   transactions count SALE receipts only; net sales are after discounts and returns.
--   *_py: same store and channel, same calendar days one year earlier (like-for-like, so
--   the running month is compared with the same days last year); NULL = no data last year.
WITH total AS (
  SELECT
    store_id,
    month,
    channel,
    region,
    MAX(business_date) AS last_business_date,
    SUM(net_sales) AS total_net_sales,
    SUM(transactions) AS total_transactions
  FROM ${catalog}.${gold_schema}.fct_sales_store_day
  GROUP BY store_id, month, channel, region
),
member AS (
  SELECT
    store_id,
    month,
    channel,
    SUM(net_sales) AS member_net_sales,
    SUM(visits) AS member_transactions
  FROM ${catalog}.${gold_schema}.fct_sales_member_txn
  GROUP BY store_id, month, channel
),
ly_total AS (
  SELECT
    m.store_id,
    m.month,
    m.channel,
    SUM(d.net_sales) AS total_net_sales_py,
    SUM(d.transactions) AS total_transactions_py
  FROM total AS m
  JOIN ${catalog}.${gold_schema}.fct_sales_store_day AS d
    ON d.store_id = m.store_id
   AND d.channel = m.channel
   AND d.business_date BETWEEN ADD_MONTHS(m.month, -12) AND ADD_MONTHS(m.last_business_date, -12)
  GROUP BY m.store_id, m.month, m.channel
),
ly_member AS (
  SELECT
    m.store_id,
    m.month,
    m.channel,
    SUM(t.net_sales) AS member_net_sales_py,
    SUM(t.visits) AS member_transactions_py
  FROM total AS m
  JOIN ${catalog}.${gold_schema}.fct_sales_member_txn AS t
    ON t.store_id = m.store_id
   AND t.channel = m.channel
   AND t.business_date BETWEEN ADD_MONTHS(m.month, -12) AND ADD_MONTHS(m.last_business_date, -12)
  GROUP BY m.store_id, m.month, m.channel
)
SELECT
  t.store_id,
  t.month,
  t.channel,
  t.region,
  t.last_business_date,
  t.total_net_sales,
  t.total_transactions,
  COALESCE(m.member_net_sales, 0) AS member_net_sales,
  COALESCE(m.member_transactions, 0) AS member_transactions,
  lt.total_net_sales_py,
  lt.total_transactions_py,
  CASE WHEN lt.store_id IS NOT NULL THEN COALESCE(lm.member_net_sales_py, 0) END AS member_net_sales_py,
  CASE WHEN lt.store_id IS NOT NULL THEN COALESCE(lm.member_transactions_py, 0) END AS member_transactions_py,
  t.month = MAX(t.month) OVER () AS is_current_month
FROM total AS t
LEFT JOIN member AS m
  ON m.store_id = t.store_id AND m.month = t.month AND m.channel = t.channel
LEFT JOIN ly_total AS lt
  ON lt.store_id = t.store_id AND lt.month = t.month AND lt.channel = t.channel
LEFT JOIN ly_member AS lm
  ON lm.store_id = t.store_id AND lm.month = t.month AND lm.channel = t.channel
