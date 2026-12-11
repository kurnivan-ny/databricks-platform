-- One row per store transfer order (STO): a store asks its DC for stock.
SELECT
  sto_id,
  store_id,
  dc_id,
  ordered_at,
  reason
FROM ${catalog}.${bronze_schema}.scm_store_orders
