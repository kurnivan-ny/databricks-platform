-- Weekly near-expiry check per location (store or DC), perishable product and check date
-- (insert-only in the source): units expiring within 7 days and within 30 days (the 30-day count
-- includes the 7-day one) and the earliest expiry date of the stock on hand. location_type is the
-- source's own STORE or DC.
SELECT
  location_type,
  location_id,
  product_id,
  CAST(check_date AS DATE) AS check_date,
  units_expiring_7d,
  units_expiring_30d,
  CAST(earliest_expiry_date AS DATE) AS earliest_expiry_date,
  created_at
FROM ${catalog}.${bronze_schema}.inventory_expiry_checks
