-- Agreed back-margin rates per supplier and year. The rebate applies to the purchases at cost
-- of a quarter above rebate_threshold.
SELECT
  supplier_id,
  CAST(year AS INT) AS year,
  CAST(listing_fee_per_sku AS DECIMAL(12, 2)) AS listing_fee_per_sku,
  CAST(display_fee_per_promo AS DECIMAL(12, 2)) AS display_fee_per_promo,
  CAST(rebate_threshold AS DECIMAL(14, 2)) AS rebate_threshold,
  CAST(rebate_pct AS DECIMAL(5, 2)) AS rebate_pct,
  updated_at
FROM ${catalog}.${bronze_schema}.merchandising_supplier_terms
