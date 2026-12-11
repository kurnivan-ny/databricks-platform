-- One row per shelf price change of a product (insert-only in the source).
-- reason LIST = a list price (also the return to list when a markdown ends),
-- MARKDOWN = the clearance price of a seasonal markdown.
SELECT
  product_id,
  CAST(valid_from AS DATE) AS valid_from,
  CAST(unit_price AS DECIMAL(12, 2)) AS unit_price,
  reason,
  created_at
FROM ${catalog}.${bronze_schema}.merchandising_price_history
