-- Store dimension for every domain (SCD Type 2): one row per store version.
-- Facts join the current version (is_current) unless they need the version valid on a day
-- (valid_from <= day AND (valid_to IS NULL OR day < valid_to)).
SELECT
  store_id,
  store_name,
  region,
  city,
  selling_area_m2,
  open_date,
  is_deleted,
  valid_from,
  valid_to,
  is_current
FROM ${catalog}.${silver_schema}.core_stores_history
