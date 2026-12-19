-- Till exceptions per store and business day (phase 13.2), next to the receipts they are measured
-- against. STORE channel (physical stores): voids exist at the till only.
--   voids         : all exceptions of the day (line voids, receipt cancels, no-sales, refunds without receipt)
--   void_amount   : value of those exceptions (0 for a no-sale, the drawer opened without a sale)
--   receipts      : SALE receipts of the day; gross_sales: gross sales of the day (before discounts and returns)
--   void rate     : voids / receipts, a ratio of sums at any level (metric view sales_void_metrics)
--   *_py          : same store and calendar day one year earlier; NULL when the store had not traded yet.
-- Cashier detail (who) is in fct_sales_void_cashier_day: receipts are not attributed to cashiers.
WITH sales AS (
  SELECT
    store_id,
    business_date,
    COUNT(DISTINCT CASE WHEN txn_type = 'SALE' THEN txn_id END) AS receipts,
    SUM(CASE WHEN txn_type = 'SALE' THEN gross_amount ELSE 0 END) AS gross_sales
  FROM ${catalog}.${silver_schema}.sales_transaction_lines
  WHERE channel = 'STORE'
  GROUP BY store_id, business_date
),
voids AS (
  SELECT
    store_id,
    business_date,
    COUNT(*) AS voids,
    SUM(amount) AS void_amount,
    SUM(CASE WHEN void_type = 'LINE_VOID' THEN 1 ELSE 0 END) AS line_voids,
    SUM(CASE WHEN void_type = 'RECEIPT_CANCEL' THEN 1 ELSE 0 END) AS receipt_cancels,
    SUM(CASE WHEN void_type = 'NO_SALE' THEN 1 ELSE 0 END) AS no_sales,
    SUM(CASE WHEN void_type = 'REFUND_NO_RECEIPT' THEN 1 ELSE 0 END) AS refunds_no_receipt
  FROM ${catalog}.${silver_schema}.sales_voids
  GROUP BY store_id, business_date
),
cy AS (
  SELECT
    COALESCE(s.store_id, v.store_id) AS store_id,
    COALESCE(s.business_date, v.business_date) AS business_date,
    COALESCE(s.receipts, 0) AS receipts,
    COALESCE(s.gross_sales, 0) AS gross_sales,
    COALESCE(v.voids, 0) AS voids,
    COALESCE(v.void_amount, 0) AS void_amount,
    COALESCE(v.line_voids, 0) AS line_voids,
    COALESCE(v.receipt_cancels, 0) AS receipt_cancels,
    COALESCE(v.no_sales, 0) AS no_sales,
    COALESCE(v.refunds_no_receipt, 0) AS refunds_no_receipt
  FROM sales AS s
  FULL OUTER JOIN voids AS v
    ON v.store_id = s.store_id AND v.business_date = s.business_date
),
bounds AS (
  SELECT MAX(business_date) AS last_date FROM cy
),
first_day AS (
  SELECT store_id, MIN(business_date) AS first_date FROM cy GROUP BY store_id
),
combined AS (
  SELECT
    store_id, business_date, receipts, gross_sales, voids, void_amount,
    line_voids, receipt_cancels, no_sales, refunds_no_receipt,
    0 AS receipts_py, 0 AS voids_py, 0 AS void_amount_py, 0 AS gross_sales_py
  FROM cy
  UNION ALL
  SELECT
    store_id, ADD_MONTHS(business_date, 12), 0, 0, 0, 0, 0, 0, 0, 0,
    receipts, voids, void_amount, gross_sales
  FROM cy
),
daily AS (
  SELECT
    store_id, business_date,
    SUM(receipts) AS receipts,
    SUM(gross_sales) AS gross_sales,
    SUM(voids) AS voids,
    SUM(void_amount) AS void_amount,
    SUM(line_voids) AS line_voids,
    SUM(receipt_cancels) AS receipt_cancels,
    SUM(no_sales) AS no_sales,
    SUM(refunds_no_receipt) AS refunds_no_receipt,
    SUM(receipts_py) AS receipts_py,
    SUM(voids_py) AS voids_py,
    SUM(void_amount_py) AS void_amount_py,
    SUM(gross_sales_py) AS gross_sales_py
  FROM combined
  GROUP BY store_id, business_date
)
SELECT
  d.store_id,
  d.business_date,
  CAST(DATE_TRUNC('MONTH', d.business_date) AS DATE) AS month,
  s.region,
  d.receipts,
  d.gross_sales,
  d.voids,
  d.void_amount,
  d.line_voids,
  d.receipt_cancels,
  d.no_sales,
  d.refunds_no_receipt,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.receipts_py END AS receipts_py,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.gross_sales_py END AS gross_sales_py,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.voids_py END AS voids_py,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.void_amount_py END AS void_amount_py
FROM daily AS d
CROSS JOIN bounds AS b
JOIN first_day AS f ON f.store_id = d.store_id
JOIN ${catalog}.${gold_schema}.dim_store AS s ON s.store_id = d.store_id AND s.is_current
WHERE d.business_date <= b.last_date
