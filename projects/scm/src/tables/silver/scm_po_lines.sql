-- One row per PO line: ordered (po_qty), quality-checked and received quantity. gr_at is
-- the goods receipt time; it is empty until the PO is received (an open line).
SELECT
  po_id,
  line_no,
  product_id,
  po_qty,
  checked_qty,
  received_qty,
  gr_at
FROM ${catalog}.${bronze_schema}.scm_po_lines
