-- One row per promotion. discount_pct is the percentage taken off the shelf price (a
-- "buy 2 get 1 free" is 33.33). funding_pct is the supplier's share of the discount.
SELECT
  promo_id,
  promo_name,
  mechanism,
  CAST(discount_pct AS DECIMAL(5, 2)) AS discount_pct,
  CAST(start_date AS DATE) AS start_date,
  CAST(end_date AS DATE) AS end_date,
  CAST(funding_pct AS DECIMAL(5, 2)) AS funding_pct,
  updated_at
FROM ${catalog}.${bronze_schema}.merchandising_promotions
