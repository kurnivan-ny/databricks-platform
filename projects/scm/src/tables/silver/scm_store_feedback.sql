-- One row per issue a store reported on a delivery (shortage, mismatch, over, damaged).
SELECT
  feedback_id,
  do_id,
  product_id,
  type,
  qty
FROM ${catalog}.${bronze_schema}.scm_store_feedback
