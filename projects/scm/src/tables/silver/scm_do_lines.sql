-- One row per DO line: ordered, picked, shipped (goods issue) and store-received quantity.
SELECT
  do_id,
  line_no,
  product_id,
  ordered_qty,
  picked_qty,
  shipped_qty,
  received_qty
FROM ${catalog}.${bronze_schema}.scm_do_lines
