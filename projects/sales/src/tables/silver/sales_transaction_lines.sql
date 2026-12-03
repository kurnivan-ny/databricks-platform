-- One row per receipt line: POS lines joined to their receipt header, with line amounts.
-- Amounts are positive for both SALE and RETURN lines; txn_type distinguishes them.
SELECT
  h.txn_id,
  h.store_id,
  h.business_date,
  h.txn_ts,
  h.txn_type,
  h.original_txn_id,
  l.line_no,
  l.product_id,
  l.quantity,
  l.unit_price,
  CAST(l.quantity * l.unit_price AS DECIMAL(12, 2)) AS gross_amount,
  l.discount_amount,
  CAST(l.quantity * l.unit_price - l.discount_amount AS DECIMAL(12, 2)) AS net_amount,
  CAST(l.quantity * l.unit_cost AS DECIMAL(12, 2)) AS cost_amount
FROM ${catalog}.${bronze_schema}.sales_pos_transaction_lines AS l
JOIN ${catalog}.${bronze_schema}.sales_pos_transactions AS h
  ON h.txn_id = l.txn_id
