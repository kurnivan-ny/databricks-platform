-- Cancelled online orders: one row per order that was placed and then cancelled. The order_id
-- has the numbering of online receipts but is never a receipt, so a cancelled order is never
-- a sale. order_value is the value of the basket the customer wanted.
SELECT
  order_id,
  store_id,
  business_date,
  ordered_at,
  cancelled_at,
  reason,
  customer_id,
  fulfillment_type,
  payment_method,
  units,
  order_value
FROM ${catalog}.${bronze_schema}.sales_pos_online_order_cancellations
