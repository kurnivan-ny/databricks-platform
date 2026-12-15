-- Web funnel per day, device and traffic source. orders = orders placed (completed + cancelled);
-- completed orders are the online sale receipts of the day, cancelled ones are listed in
-- sales_online_cancellations.
SELECT
  business_date,
  device,
  source,
  sessions,
  product_views,
  add_to_cart,
  checkouts_started,
  orders,
  cancelled_orders
FROM ${catalog}.${bronze_schema}.sales_pos_web_sessions_day
