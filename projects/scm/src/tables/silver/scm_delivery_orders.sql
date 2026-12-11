-- One row per delivery order (DO) from a DC to a store. eta is the planned arrival, ata the
-- actual arrival; gi_at is the goods issue, store_gr_at the store's goods receipt and
-- pod_back_at the signed proof of delivery. Each stays empty until the step happened.
SELECT
  do_id,
  sto_id,
  transporter_id,
  eta,
  ata,
  gi_at,
  store_gr_at,
  pod_back_at,
  status,
  CAST(transport_cost AS DECIMAL(12, 2)) AS transport_cost
FROM ${catalog}.${bronze_schema}.scm_delivery_orders
