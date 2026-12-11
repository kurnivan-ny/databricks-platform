-- Additive measures per store and business day (fact: store x day).
--   store attributes come from gold.dim_store, current version (core project)
--   net sales = gross sales - discounts - returns (excl. VAT)
--   COGS      = cost of units sold - cost of units returned
--   transactions / units count SALE receipts only
--   channel: STORE or ONLINE (online orders book to the fulfilling store, or S900 Online);
--   is_virtual flags the online store. Door counters exist for the STORE channel only, so
--   traffic is 0 on ONLINE rows. The month facts (and so every store KPI) read STORE only.
--   click_collect_transactions: SALE receipts of online orders collected in store (the rest of
--   the online orders are home deliveries); read by fct_sales_channel_month.
WITH line_totals AS (
  SELECT
    store_id,
    business_date,
    channel,
    SUM(CASE WHEN txn_type = 'SALE' THEN gross_amount ELSE 0 END) AS gross_sales,
    SUM(CASE WHEN txn_type = 'SALE' THEN discount_amount ELSE 0 END) AS discounts,
    SUM(CASE WHEN txn_type = 'RETURN' THEN net_amount ELSE 0 END) AS returns,
    SUM(CASE WHEN txn_type = 'SALE' THEN cost_amount ELSE -cost_amount END) AS cogs,
    SUM(CASE WHEN txn_type = 'SALE' THEN quantity ELSE 0 END) AS units_sold,
    SUM(CASE WHEN txn_type = 'RETURN' THEN quantity ELSE 0 END) AS units_returned,
    COUNT(DISTINCT CASE WHEN txn_type = 'SALE' THEN txn_id END) AS transactions,
    COUNT(DISTINCT CASE WHEN txn_type = 'RETURN' THEN txn_id END) AS return_transactions,
    COUNT(DISTINCT CASE WHEN txn_type = 'SALE' AND fulfillment_type = 'CLICK_COLLECT' THEN txn_id END)
      AS click_collect_transactions
  FROM ${catalog}.${silver_schema}.sales_transaction_lines
  GROUP BY store_id, business_date, channel
),
store_days AS (
  SELECT store_id, business_date, channel FROM line_totals
  UNION
  SELECT store_id, business_date, 'STORE' AS channel FROM ${catalog}.${silver_schema}.sales_store_traffic
)
SELECT
  d.store_id,
  d.business_date,
  d.channel,
  CAST(DATE_TRUNC('MONTH', d.business_date) AS DATE) AS month,
  s.store_name,
  s.region,
  s.city,
  s.selling_area_m2,
  s.open_date,
  s.is_virtual,
  COALESCE(l.gross_sales, 0) AS gross_sales,
  COALESCE(l.discounts, 0) AS discounts,
  COALESCE(l.returns, 0) AS returns,
  COALESCE(l.gross_sales, 0) - COALESCE(l.discounts, 0) - COALESCE(l.returns, 0) AS net_sales,
  COALESCE(l.cogs, 0) AS cogs,
  COALESCE(l.units_sold, 0) AS units_sold,
  COALESCE(l.units_returned, 0) AS units_returned,
  COALESCE(l.transactions, 0) AS transactions,
  COALESCE(l.return_transactions, 0) AS return_transactions,
  COALESCE(l.click_collect_transactions, 0) AS click_collect_transactions,
  COALESCE(t.visitors, 0) AS traffic
FROM store_days AS d
JOIN ${catalog}.${gold_schema}.dim_store AS s
  ON s.store_id = d.store_id AND s.is_current
LEFT JOIN line_totals AS l
  ON l.store_id = d.store_id AND l.business_date = d.business_date AND l.channel = d.channel
LEFT JOIN ${catalog}.${silver_schema}.sales_store_traffic AS t
  ON t.store_id = d.store_id AND t.business_date = d.business_date AND d.channel = 'STORE'
