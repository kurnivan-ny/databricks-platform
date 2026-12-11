-- Additive sales measures per store, product, business day and channel (phase 8). One row per
-- combination with sales or returns (not zero-filled); keys, measures and region only: store and
-- product attributes come from gold.dim_store / dim_product.
--   channel   : STORE or ONLINE; an online order without a fulfilling store books to the
--               virtual store S900 Online (same rule as fct_sales_store_day)
--   net sales = gross sales - discounts - returns (excl. VAT); units_sold / transactions
--   count SALE lines only, returns have their own columns
--   cogs      = cost of units sold - cost of units returned (confidential: ABAC mask)
--   promo_*   = the part of the SALE lines that carried a promotion (promo_id set): the
--               source merchandising reads for promotion performance (gold only, no silver)
-- Reads the cleaned lines directly, so the totals reconcile with fct_sales_store_day
-- (quality check product_day_matches_store_day).
SELECT
  l.business_date,
  CAST(DATE_TRUNC('MONTH', l.business_date) AS DATE) AS month,
  l.store_id,
  s.region,
  l.product_id,
  l.channel,
  SUM(CASE WHEN l.txn_type = 'SALE' THEN l.gross_amount ELSE 0 END) AS gross_sales,
  SUM(CASE WHEN l.txn_type = 'SALE' THEN l.discount_amount ELSE 0 END) AS discounts,
  SUM(CASE WHEN l.txn_type = 'RETURN' THEN l.net_amount ELSE 0 END) AS returns,
  SUM(CASE WHEN l.txn_type = 'SALE' THEN l.gross_amount ELSE 0 END)
    - SUM(CASE WHEN l.txn_type = 'SALE' THEN l.discount_amount ELSE 0 END)
    - SUM(CASE WHEN l.txn_type = 'RETURN' THEN l.net_amount ELSE 0 END) AS net_sales,
  SUM(CASE WHEN l.txn_type = 'SALE' THEN l.cost_amount ELSE -l.cost_amount END) AS cogs,
  SUM(CASE WHEN l.txn_type = 'SALE' THEN l.quantity ELSE 0 END) AS units_sold,
  SUM(CASE WHEN l.txn_type = 'RETURN' THEN l.quantity ELSE 0 END) AS units_returned,
  COUNT(DISTINCT CASE WHEN l.txn_type = 'SALE' THEN l.txn_id END) AS transactions,
  SUM(CASE WHEN l.txn_type = 'SALE' AND l.promo_id IS NOT NULL THEN l.quantity ELSE 0 END) AS promo_units,
  SUM(CASE WHEN l.txn_type = 'SALE' AND l.promo_id IS NOT NULL THEN l.gross_amount ELSE 0 END) AS promo_gross_sales,
  SUM(CASE WHEN l.txn_type = 'SALE' AND l.promo_id IS NOT NULL THEN l.discount_amount ELSE 0 END) AS promo_discounts
FROM ${catalog}.${silver_schema}.sales_transaction_lines AS l
JOIN ${catalog}.${gold_schema}.dim_store AS s
  ON s.store_id = l.store_id AND s.is_current
GROUP BY l.business_date, l.store_id, s.region, l.product_id, l.channel
