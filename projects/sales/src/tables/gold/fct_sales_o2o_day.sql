-- Online-to-offline (O2O) measures per store and business day (phase 13.2). A row belongs to the store
-- that carries the event; a column says which one:
--   fulfilling store (the receipt's store; the virtual store S900 Online = shipped from a DC):
--     online_orders, store_fulfilled_orders, dc_fulfilled_orders, click_collect_orders, uncollected_*
--   returning store (the store of the RETURN receipt): boris_returns / boris_return_amount, courier_returns
--   ordering store (the store whose staff placed the order): endless_aisle_orders, endless_aisle_sales
-- Definitions:
--   BORIS (buy online, return in store) : RETURN receipt of an online order with return_channel = 'BORIS'.
--   uncollected_orders                  : click-and-collect orders never picked up; the sale is reversed as a
--                                         return at the pickup deadline (return_channel = 'NOT_COLLECTED'), so
--                                         it lowers net sales that day, not on the day of the order.
--   endless aisle                       : online home-delivery order placed by store staff when the shelf is
--                                         empty (order_origin = 'ENDLESS_AISLE'), served from the DC; its sale
--                                         is attributed to the ordering store (endless_aisle_sales =
--                                         gross - discounts, before returns).
--   customer online returns             : boris_returns + courier_returns (NOT_COLLECTED is no customer return).
--   *_py : same store and calendar day one year earlier; NULL when the store had not traded yet that day.
WITH online_sales AS (
  SELECT
    l.txn_id,
    l.store_id,
    l.ordering_store_id,
    l.business_date,
    l.order_origin,
    l.fulfillment_type,
    SUM(l.net_amount) AS sale_amount
  FROM ${catalog}.${silver_schema}.sales_transaction_lines AS l
  WHERE l.channel = 'ONLINE' AND l.txn_type = 'SALE'
  GROUP BY l.txn_id, l.store_id, l.ordering_store_id, l.business_date, l.order_origin, l.fulfillment_type
),
online_returns AS (
  SELECT
    txn_id,
    store_id,
    business_date,
    return_channel,
    SUM(net_amount) AS return_amount
  FROM ${catalog}.${silver_schema}.sales_transaction_lines
  WHERE channel = 'ONLINE' AND txn_type = 'RETURN'
  GROUP BY txn_id, store_id, business_date, return_channel
),
events AS (
  SELECT
    o.store_id, o.business_date,
    1 AS online_orders,
    CASE WHEN s.is_virtual THEN 0 ELSE 1 END AS store_fulfilled_orders,
    CASE WHEN s.is_virtual THEN 1 ELSE 0 END AS dc_fulfilled_orders,
    CASE WHEN o.fulfillment_type = 'CLICK_COLLECT' THEN 1 ELSE 0 END AS click_collect_orders,
    0 AS boris_returns, CAST(0 AS DECIMAL(12, 2)) AS boris_return_amount, 0 AS courier_returns,
    0 AS uncollected_orders, CAST(0 AS DECIMAL(12, 2)) AS uncollected_amount,
    0 AS endless_aisle_orders, CAST(0 AS DECIMAL(12, 2)) AS endless_aisle_sales
  FROM online_sales AS o
  JOIN ${catalog}.${gold_schema}.dim_store AS s ON s.store_id = o.store_id AND s.is_current
  UNION ALL
  SELECT
    r.store_id, r.business_date,
    0, 0, 0, 0,
    CASE WHEN r.return_channel = 'BORIS' THEN 1 ELSE 0 END,
    CASE WHEN r.return_channel = 'BORIS' THEN r.return_amount ELSE 0 END,
    CASE WHEN r.return_channel = 'COURIER' THEN 1 ELSE 0 END,
    CASE WHEN r.return_channel = 'NOT_COLLECTED' THEN 1 ELSE 0 END,
    CASE WHEN r.return_channel = 'NOT_COLLECTED' THEN r.return_amount ELSE 0 END,
    0, 0
  FROM online_returns AS r
  UNION ALL
  SELECT
    o.ordering_store_id, o.business_date,
    0, 0, 0, 0, 0, 0, 0, 0, 0,
    1, o.sale_amount
  FROM online_sales AS o
  WHERE o.order_origin = 'ENDLESS_AISLE' AND o.ordering_store_id IS NOT NULL
),
cy AS (
  SELECT
    store_id, business_date,
    SUM(online_orders) AS online_orders,
    SUM(store_fulfilled_orders) AS store_fulfilled_orders,
    SUM(dc_fulfilled_orders) AS dc_fulfilled_orders,
    SUM(click_collect_orders) AS click_collect_orders,
    SUM(boris_returns) AS boris_returns,
    SUM(boris_return_amount) AS boris_return_amount,
    SUM(courier_returns) AS courier_returns,
    SUM(uncollected_orders) AS uncollected_orders,
    SUM(uncollected_amount) AS uncollected_amount,
    SUM(endless_aisle_orders) AS endless_aisle_orders,
    SUM(endless_aisle_sales) AS endless_aisle_sales
  FROM events
  GROUP BY store_id, business_date
),
bounds AS (
  SELECT MAX(business_date) AS last_date FROM cy
),
first_day AS (
  SELECT store_id, MIN(business_date) AS first_date FROM cy GROUP BY store_id
),
combined AS (
  SELECT
    store_id, business_date,
    online_orders, store_fulfilled_orders, dc_fulfilled_orders, click_collect_orders,
    boris_returns, boris_return_amount, courier_returns, uncollected_orders, uncollected_amount,
    endless_aisle_orders, endless_aisle_sales,
    0 AS online_orders_py, 0 AS store_fulfilled_orders_py, 0 AS click_collect_orders_py,
    0 AS boris_returns_py, 0 AS courier_returns_py, 0 AS uncollected_orders_py,
    0 AS endless_aisle_orders_py, CAST(0 AS DECIMAL(12, 2)) AS endless_aisle_sales_py
  FROM cy
  UNION ALL
  SELECT
    store_id, ADD_MONTHS(business_date, 12),
    0, 0, 0, 0, 0, CAST(0 AS DECIMAL(12, 2)), 0, 0, CAST(0 AS DECIMAL(12, 2)), 0, CAST(0 AS DECIMAL(12, 2)),
    online_orders, store_fulfilled_orders, click_collect_orders,
    boris_returns, courier_returns, uncollected_orders,
    endless_aisle_orders, endless_aisle_sales
  FROM cy
),
daily AS (
  SELECT
    store_id, business_date,
    SUM(online_orders) AS online_orders,
    SUM(store_fulfilled_orders) AS store_fulfilled_orders,
    SUM(dc_fulfilled_orders) AS dc_fulfilled_orders,
    SUM(click_collect_orders) AS click_collect_orders,
    SUM(boris_returns) AS boris_returns,
    SUM(boris_return_amount) AS boris_return_amount,
    SUM(courier_returns) AS courier_returns,
    SUM(uncollected_orders) AS uncollected_orders,
    SUM(uncollected_amount) AS uncollected_amount,
    SUM(endless_aisle_orders) AS endless_aisle_orders,
    SUM(endless_aisle_sales) AS endless_aisle_sales,
    SUM(online_orders_py) AS online_orders_py,
    SUM(store_fulfilled_orders_py) AS store_fulfilled_orders_py,
    SUM(click_collect_orders_py) AS click_collect_orders_py,
    SUM(boris_returns_py) AS boris_returns_py,
    SUM(courier_returns_py) AS courier_returns_py,
    SUM(uncollected_orders_py) AS uncollected_orders_py,
    SUM(endless_aisle_orders_py) AS endless_aisle_orders_py,
    SUM(endless_aisle_sales_py) AS endless_aisle_sales_py
  FROM combined
  GROUP BY store_id, business_date
)
SELECT
  d.store_id,
  d.business_date,
  CAST(DATE_TRUNC('MONTH', d.business_date) AS DATE) AS month,
  s.region,
  d.online_orders,
  d.store_fulfilled_orders,
  d.dc_fulfilled_orders,
  d.click_collect_orders,
  d.boris_returns,
  d.boris_return_amount,
  d.courier_returns,
  d.uncollected_orders,
  d.uncollected_amount,
  d.endless_aisle_orders,
  d.endless_aisle_sales,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.online_orders_py END AS online_orders_py,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.store_fulfilled_orders_py END AS store_fulfilled_orders_py,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.click_collect_orders_py END AS click_collect_orders_py,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.boris_returns_py END AS boris_returns_py,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.courier_returns_py END AS courier_returns_py,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.uncollected_orders_py END AS uncollected_orders_py,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.endless_aisle_orders_py END AS endless_aisle_orders_py,
  CASE WHEN f.first_date <= ADD_MONTHS(d.business_date, -12) THEN d.endless_aisle_sales_py END AS endless_aisle_sales_py
FROM daily AS d
CROSS JOIN bounds AS b
JOIN first_day AS f ON f.store_id = d.store_id
JOIN ${catalog}.${gold_schema}.dim_store AS s ON s.store_id = d.store_id AND s.is_current
WHERE d.business_date <= b.last_date
