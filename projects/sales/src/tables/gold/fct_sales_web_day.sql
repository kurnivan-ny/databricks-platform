-- Web funnel per business day, device and traffic source (phase 13.2). Not store-level: no region.
--   orders           : orders placed (completed + cancelled)
--   cancelled_orders : placed and then cancelled (listed with their reason in fct_sales_online_day)
--   completed_orders : orders - cancelled_orders = the web and app sale receipts of the day (endless-aisle
--                      orders are placed by store staff, not on the web, so they are not in the funnel)
--   web conversion   : completed_orders / sessions (metric view sales_web_metrics)
--   *_py             : same device, source and calendar day one year earlier; NULL before the funnel exists.
WITH cy AS (
  SELECT
    business_date, device, source,
    sessions, product_views, add_to_cart, checkouts_started, orders, cancelled_orders
  FROM ${catalog}.${silver_schema}.sales_web_sessions_day
),
bounds AS (
  SELECT MIN(business_date) AS first_date, MAX(business_date) AS last_date FROM cy
),
combined AS (
  SELECT
    business_date, device, source,
    sessions, product_views, add_to_cart, checkouts_started, orders, cancelled_orders,
    0 AS sessions_py, 0 AS add_to_cart_py, 0 AS orders_py, 0 AS cancelled_orders_py
  FROM cy
  UNION ALL
  SELECT
    ADD_MONTHS(business_date, 12), device, source,
    0, 0, 0, 0, 0, 0,
    sessions, add_to_cart, orders, cancelled_orders
  FROM cy
),
daily AS (
  SELECT
    business_date, device, source,
    SUM(sessions) AS sessions,
    SUM(product_views) AS product_views,
    SUM(add_to_cart) AS add_to_cart,
    SUM(checkouts_started) AS checkouts_started,
    SUM(orders) AS orders,
    SUM(cancelled_orders) AS cancelled_orders,
    SUM(sessions_py) AS sessions_py,
    SUM(add_to_cart_py) AS add_to_cart_py,
    SUM(orders_py) AS orders_py,
    SUM(cancelled_orders_py) AS cancelled_orders_py
  FROM combined
  GROUP BY business_date, device, source
)
SELECT
  d.business_date,
  d.device,
  d.source,
  CAST(DATE_TRUNC('MONTH', d.business_date) AS DATE) AS month,
  d.sessions,
  d.product_views,
  d.add_to_cart,
  d.checkouts_started,
  d.orders,
  d.cancelled_orders,
  d.orders - d.cancelled_orders AS completed_orders,
  CASE WHEN ADD_MONTHS(d.business_date, -12) >= b.first_date THEN d.sessions_py END AS sessions_py,
  CASE WHEN ADD_MONTHS(d.business_date, -12) >= b.first_date THEN d.add_to_cart_py END AS add_to_cart_py,
  CASE WHEN ADD_MONTHS(d.business_date, -12) >= b.first_date THEN d.orders_py END AS orders_py,
  CASE WHEN ADD_MONTHS(d.business_date, -12) >= b.first_date THEN d.cancelled_orders_py END AS cancelled_orders_py,
  CASE WHEN ADD_MONTHS(d.business_date, -12) >= b.first_date
    THEN d.orders_py - d.cancelled_orders_py END AS completed_orders_py
FROM daily AS d
CROSS JOIN bounds AS b
WHERE d.business_date <= b.last_date
