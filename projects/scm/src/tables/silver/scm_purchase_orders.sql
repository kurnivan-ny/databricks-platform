-- One row per supplier purchase order to a DC. ordered_at is when the PO was created,
-- released_at when it went to the supplier, expected_at the date the supplier promised.
SELECT
  po_id,
  supplier_id,
  dc_id,
  ordered_at,
  released_at,
  expected_at,
  status
FROM ${catalog}.${bronze_schema}.scm_purchase_orders
