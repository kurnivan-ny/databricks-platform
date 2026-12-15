-- Category pairs bought together, per region and month (phase 13.2), over all sale receipts of all channels
-- (online orders of the virtual store S900 have no region: their pairs are the NULL-region rows).
-- One row per unordered pair of product categories (category_a < category_b alphabetically) for every region
-- and month, also when no receipt has both (0): with six categories that is 15 pairs per region and
-- month, so all pairs are kept (the denominators then add up right) and pair_rank (1 = most receipts with
-- both) lets a report take the top N.
--   receipts_with_both : receipts with both categories
--   receipts_with_a / receipts_with_b : receipts with the category (all receipts, not only those with the pair)
--   receipts_total     : all sale receipts of the region and month
--   attach rate (a to b) = receipts_with_both / receipts_with_a; lift = both x total / (with_a x with_b)
--   (computed in the metric view sales_basket_pair_metrics). No last-year columns: a pair ranking has no useful LY.
WITH receipt_category AS (
  SELECT DISTINCT
    l.txn_id,
    s.region,
    CAST(DATE_TRUNC('MONTH', l.business_date) AS DATE) AS month,
    p.category
  FROM ${catalog}.${silver_schema}.sales_transaction_lines AS l
  JOIN ${catalog}.${gold_schema}.dim_product AS p ON p.product_id = l.product_id AND p.is_current
  JOIN ${catalog}.${gold_schema}.dim_store AS s ON s.store_id = l.store_id AND s.is_current
  WHERE l.txn_type = 'SALE'
),
pairs AS (
  SELECT
    a.region,
    a.month,
    a.category AS category_a,
    b.category AS category_b,
    COUNT(*) AS receipts_with_both
  FROM receipt_category AS a
  JOIN receipt_category AS b ON b.txn_id = a.txn_id AND a.category < b.category
  GROUP BY a.region, a.month, a.category, b.category
),
with_category AS (
  SELECT region, month, category, COUNT(*) AS receipts_with
  FROM receipt_category
  GROUP BY region, month, category
),
totals AS (
  SELECT region, month, COUNT(DISTINCT txn_id) AS receipts_total
  FROM receipt_category
  GROUP BY region, month
),
category_pairs AS (
  SELECT a.category AS category_a, b.category AS category_b
  FROM (SELECT DISTINCT category FROM ${catalog}.${gold_schema}.dim_product WHERE is_current) AS a
  JOIN (SELECT DISTINCT category FROM ${catalog}.${gold_schema}.dim_product WHERE is_current) AS b
    ON a.category < b.category
)
SELECT
  t.region,
  t.month,
  cp.category_a,
  cp.category_b,
  COALESCE(p.receipts_with_both, 0) AS receipts_with_both,
  COALESCE(wa.receipts_with, 0) AS receipts_with_a,
  COALESCE(wb.receipts_with, 0) AS receipts_with_b,
  t.receipts_total,
  ROW_NUMBER() OVER (
    PARTITION BY t.region, t.month
    ORDER BY COALESCE(p.receipts_with_both, 0) DESC, cp.category_a, cp.category_b) AS pair_rank
FROM totals AS t
CROSS JOIN category_pairs AS cp
LEFT JOIN pairs AS p
  ON p.region <=> t.region AND p.month = t.month
 AND p.category_a = cp.category_a AND p.category_b = cp.category_b
LEFT JOIN with_category AS wa
  ON wa.region <=> t.region AND wa.month = t.month AND wa.category = cp.category_a
LEFT JOIN with_category AS wb
  ON wb.region <=> t.region AND wb.month = t.month AND wb.category = cp.category_b
