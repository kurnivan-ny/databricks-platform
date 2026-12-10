-- One row per receipt line: POS lines joined to their receipt header, with line amounts.
-- Amounts are positive for both SALE and RETURN lines; txn_type distinguishes them.
-- channel: STORE (till) or ONLINE. An online order without a fulfilling store books to the
-- virtual store S900 Online; a store receipt without store_id stays NULL (a source defect,
-- quarantined by the store_id_present check). customer_id is NULL for anonymous receipts.
SELECT
  h.txn_id,
  CASE WHEN h.store_id IS NULL AND h.channel = 'ONLINE' THEN 'S900' ELSE h.store_id END AS store_id,
  COALESCE(h.channel, 'STORE') AS channel,
  h.customer_id,
  h.fulfillment_type,
  h.business_date,
  h.txn_ts,
  h.txn_type,
  h.original_txn_id,
  l.line_no,
  l.product_id,
  l.promo_id,
  l.quantity,
  l.unit_price,
  CAST(l.quantity * l.unit_price AS DECIMAL(12, 2)) AS gross_amount,
  l.discount_amount,
  CAST(l.quantity * l.unit_price - l.discount_amount AS DECIMAL(12, 2)) AS net_amount,
  CAST(l.quantity * l.unit_cost AS DECIMAL(12, 2)) AS cost_amount
FROM ${catalog}.${bronze_schema}.sales_pos_transaction_lines AS l
JOIN ${catalog}.${bronze_schema}.sales_pos_transactions AS h
  ON h.txn_id = l.txn_id
