-- Store master data as SCD Type 2 (write: scd2): one row per store version. A change in
-- name, region, city, selling area, open date or the soft-delete flag opens a new version,
-- valid from the source updated_at. History starts at the first build.
SELECT
  store_id,
  store_name,
  region,
  city,
  selling_area_m2,
  open_date,
  is_deleted,
  updated_at
FROM ${catalog}.${bronze_schema}.sales_pos_stores
