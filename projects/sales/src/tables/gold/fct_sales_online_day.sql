-- Completed and cancelled online orders per store, business day and fulfillment type (phase 13.2).
-- Online orders book to the fulfilling store or to the virtual store S900 Online (no region).
--   orders / sale_amount : online SALE receipts (the same receipts as the ONLINE rows of fct_sales_store_day;
--                          sale_amount = gross - discounts, before returns)
--   cancelled_*          : orders placed and then cancelled, by reason; a cancelled order is never a receipt, so
--                          it never enters net sales (checked by a job check). cancelled_value is the basket
--                          the customer wanted.
--   placed_orders        : orders + cancelled_orders; cancel rate = cancelled_orders / placed_orders
--   *_py                 : same store, fulfillment type and calendar day one year earlier; NULL when the store
--                          had not traded yet that day.
WITH sales AS (
  SELECT
    store_id,
    business_date,
    fulfillment_type,
    COUNT(DISTINCT txn_id) AS orders,
    SUM(net_amount) AS sale_amount
  FROM ${catalog}.${silver_schema}.sales_transaction_lines
  WHERE channel = 'ONLINE' AND txn_type = 'SALE'
  GROUP BY store_id, business_date, fulfillment_type
),
cancelled AS (
  SELECT
    store_id,
    business_date,
    fulfillment_type,
    COUNT(*) AS cancelled_orders,
    SUM(CASE WHEN reason = 'CUSTOMER' THEN 1 ELSE 0 END) AS cancelled_customer,
    SUM(CASE WHEN reason = 'OUT_OF_STOCK' THEN 1 ELSE 0 END) AS cancelled_out_of_stock,
    SUM(CASE WHEN reason = 'PAYMENT_FAILED' THEN 1 ELSE 0 END) AS cancelled_payment_failed,
    SUM(units) AS cancelled_units,
    SUM(order_value) AS cancelled_value
  FROM ${catalog}.${silver_schema}.sales_online_cancellations
  GROUP BY store_id, business_date, fulfillment_type
),
cy AS (
  SELECT
    COALESCE(s.store_id, c.store_id) AS store_id,
    COALESCE(s.business_date, c.business_date) AS business_date,
    COALESCE(s.fulfillment_type, c.fulfillment_type) AS fulfillment_type,
    COALESCE(s.orders, 0) AS orders,
    COALESCE(s.sale_amount, 0) AS sale_amount,
    COALESCE(c.cancelled_orders, 0) AS cancelled_orders,
    COALESCE(c.cancelled_customer, 0) AS cancelled_customer,
    COALESCE(c.cancelled_out_of_stock, 0) AS cancelled_out_of_stock,
    COALESCE(c.cancelled_payment_failed, 0) AS cancelled_payment_failed,
    COALESCE(c.cancelled_units, 0) AS cancelled_units,
    COALESCE(c.cancelled_value, 0) AS cancelled_value
  FROM sales AS s
  FULL OUTER JOIN cancelled AS c
    ON c.store_id = s.store_id AND c.business_date = s.business_date
   AND c.fulfillment_type = s.fulfillment_type
),
bounds AS (
  SELECT MAX(business_date) AS last_date FROM cy
),
first_day AS (
  SELECT store_id, MIN(business_date) AS first_date FROM cy GROUP BY store_id
),
combined AS (
  SELECT
    store_id, business_date, fulfillment_type,
    orders, sale_amount, cancelled_orders, cancelled_customer, cancelled_out_of_stock,
    cancelled_payment_failed, cancelled_units, cancelled_value,
    0 AS orders_py, 0 AS sale_amount_py, 0 AS cancelled_orders_py
  FROM cy
  UNION ALL
  SELECT
    store_id, ADD_MONTHS(business_date, 12), fulfillment_type,
    0, 0, 0, 0, 0, 0, 0, 0,
    orders, sale_amount, cancelled_orders
  FROM cy
),
daily AS (
  SELECT
    store_id, business_date, fulfillment_type,
    SUM(orders) AS orders,
    SUM(sale_amount) AS sale_amount,
    SUM(cancelled_orders) AS cancelled_orders,
    SUM(cancelled_customer) AS cancelled_customer,
    SUM(cancelled_out_of_stock) AS cancelled_out_of_stock,
    SUM(cancelled_payment_failed) AS cancelled_payment_failed,
    SUM(cancelled_units) AS cancelled_units,
    SUM(cancelled_value) AS cancelled_value,
    SUM(orders_py) AS orders_py,
    SUM(sale_amount_py) AS sale_amount_py,
    SUM(cancelled_orders_py) AS cancelled_orders_py
  FROM combined
  GROUP BY store_id, business_date, fulfillment_type
)
SELECT
  d.store_id,
  d.business_date,
  d.fulfillment_type,
  CAST(DATE_TRUNC('MONTH', d.business_date) AS DATE) AS month,
  s.region,
  d.orders,
  d.sale_amount,
  d.cancelled_orders,
  d.orders + d.cancelled_orders AS placed_orders,
  d.cancelled_customer,
  d.cancelled_out_of_stock,
  d.cancelled_payment_failed,
  d.cancelled_units,
  d.cancelled_value,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.orders_py END AS orders_py,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.sale_amount_py END AS sale_amount_py,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.cancelled_orders_py END AS cancelled_orders_py,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12)
    THEN d.orders_py + d.cancelled_orders_py END AS placed_orders_py
FROM daily AS d
CROSS JOIN bounds AS b
JOIN first_day AS f ON f.store_id = d.store_id
JOIN ${catalog}.${gold_schema}.dim_store AS s ON s.store_id = d.store_id AND s.is_current
WHERE d.business_date <= b.last_date
