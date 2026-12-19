-- Weekly shelf price of a product at a competitor (a Monday check; insert-only in the source).
SELECT
  CAST(price_week AS DATE) AS price_week,
  product_id,
  competitor,
  CAST(competitor_price AS DECIMAL(12, 2)) AS competitor_price,
  updated_at
FROM ${catalog}.${bronze_schema}.merchandising_competitor_prices
