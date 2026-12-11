-- One row per member receipt (a sale or a return with a customer_id): the member part of
-- the sales fact, kept at receipt grain so the crm project can build member sales, visits
-- and campaign attribution without reading sales silver.
--   customer_id  pseudonymous member key (no personal data); anonymous receipts are not here
--   net_sales    same definition as fct_sales_store_day: gross - discounts - returns, so the
--                member rows add up to the member part of the store-day fact
--   visits       1 for a SALE receipt (a return is not a visit)
--   store_id / channel are the selling store and channel, as in fct_sales_store_day
WITH receipts AS (
  SELECT
    txn_id,
    customer_id,
    store_id,
    channel,
    business_date,
    txn_type,
    SUM(CASE WHEN txn_type = 'SALE' THEN gross_amount ELSE 0 END) AS gross_sales,
    SUM(CASE WHEN txn_type = 'SALE' THEN discount_amount ELSE 0 END) AS discounts,
    SUM(CASE WHEN txn_type = 'RETURN' THEN net_amount ELSE 0 END) AS returns,
    SUM(CASE WHEN txn_type = 'SALE' THEN quantity ELSE 0 END) AS units_sold
  FROM ${catalog}.${silver_schema}.sales_transaction_lines
  WHERE customer_id IS NOT NULL
  GROUP BY txn_id, customer_id, store_id, channel, business_date, txn_type
)
SELECT
  r.txn_id,
  r.customer_id,
  r.store_id,
  r.channel,
  r.business_date,
  CAST(DATE_TRUNC('MONTH', r.business_date) AS DATE) AS month,
  r.txn_type,
  s.region,
  r.gross_sales,
  r.discounts,
  r.returns,
  r.gross_sales - r.discounts - r.returns AS net_sales,
  r.units_sold,
  CASE WHEN r.txn_type = 'SALE' THEN 1 ELSE 0 END AS visits
FROM receipts AS r
JOIN ${catalog}.${gold_schema}.dim_store AS s
  ON s.store_id = r.store_id AND s.is_current
