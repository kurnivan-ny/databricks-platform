-- One row per online order: fulfilled_from is a DC id or a store id; promised_at is 24 hours
-- after the order. A delivery order has shipped_at; a click-and-collect order has not
-- (picked_at = ready for pickup, delivered_at = collected).
SELECT
  order_id,
  fulfilled_from,
  promised_at,
  picked_at,
  shipped_at,
  delivered_at,
  status
FROM ${catalog}.${bronze_schema}.scm_fulfillment_orders
