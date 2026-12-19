-- Payment mix per store, business day, channel and payment method (phase 13.2).
--   payment_method : CASH, DEBIT, CREDIT, QRIS, EWALLET or GIFT_CARD (a redemption of a gift card or
--                    store credit is a tender, never a sale of its own). A return is paid back the way the
--                    sale was paid; UNKNOWN when the receipt has no method.
--   sale_amount    : value of the SALE receipts paid this way (gross - discounts, excl. VAT); the tender mix.
--   refund_amount  : value of the RETURN receipts paid back this way.
--   net_amount     : sale_amount - refund_amount. Over the methods of a store-day it equals net sales of
--                    fct_sales_store_day, gift card included: a gift card or store credit SALE is not in
--                    pos.transactions at all, so it is never net sales (see fct_sales_giftcard_day).
--   *_py           : same store, channel, method and calendar day one year earlier; NULL when the store had
--                    not traded yet that day (0 when it had, but no receipt used the method).
WITH cy AS (
  SELECT
    store_id,
    business_date,
    channel,
    COALESCE(payment_method, 'UNKNOWN') AS payment_method,
    COUNT(DISTINCT CASE WHEN txn_type = 'SALE' THEN txn_id END) AS receipts,
    SUM(CASE WHEN txn_type = 'SALE' THEN net_amount ELSE 0 END) AS sale_amount,
    COUNT(DISTINCT CASE WHEN txn_type = 'RETURN' THEN txn_id END) AS return_receipts,
    SUM(CASE WHEN txn_type = 'RETURN' THEN net_amount ELSE 0 END) AS refund_amount
  FROM ${catalog}.${silver_schema}.sales_transaction_lines
  GROUP BY store_id, business_date, channel, COALESCE(payment_method, 'UNKNOWN')
),
bounds AS (
  SELECT MAX(business_date) AS last_date FROM cy
),
first_day AS (
  SELECT store_id, MIN(business_date) AS first_date FROM cy GROUP BY store_id
),
combined AS (
  SELECT
    store_id, business_date, channel, payment_method,
    receipts, sale_amount, return_receipts, refund_amount,
    0 AS receipts_py, 0 AS sale_amount_py, 0 AS return_receipts_py, 0 AS refund_amount_py
  FROM cy
  UNION ALL
  SELECT
    store_id, ADD_MONTHS(business_date, 12), channel, payment_method,
    0, 0, 0, 0,
    receipts, sale_amount, return_receipts, refund_amount
  FROM cy
),
daily AS (
  SELECT
    store_id, business_date, channel, payment_method,
    SUM(receipts) AS receipts,
    SUM(sale_amount) AS sale_amount,
    SUM(return_receipts) AS return_receipts,
    SUM(refund_amount) AS refund_amount,
    SUM(receipts_py) AS receipts_py,
    SUM(sale_amount_py) AS sale_amount_py,
    SUM(return_receipts_py) AS return_receipts_py,
    SUM(refund_amount_py) AS refund_amount_py
  FROM combined
  GROUP BY store_id, business_date, channel, payment_method
)
SELECT
  d.store_id,
  d.business_date,
  d.channel,
  d.payment_method,
  CAST(DATE_TRUNC('MONTH', d.business_date) AS DATE) AS month,
  s.region,
  d.receipts,
  d.sale_amount,
  d.return_receipts,
  d.refund_amount,
  d.sale_amount - d.refund_amount AS net_amount,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.receipts_py END AS receipts_py,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.sale_amount_py END AS sale_amount_py,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.return_receipts_py END AS return_receipts_py,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.refund_amount_py END AS refund_amount_py,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12)
    THEN d.sale_amount_py - d.refund_amount_py END AS net_amount_py
FROM daily AS d
CROSS JOIN bounds AS b
JOIN first_day AS f ON f.store_id = d.store_id
JOIN ${catalog}.${gold_schema}.dim_store AS s ON s.store_id = d.store_id AND s.is_current
WHERE d.business_date <= b.last_date
