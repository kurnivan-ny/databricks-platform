-- Product master data as SCD Type 2 (write: scd2): one row per product version. A change in
-- name, category, subcategory, brand, price, cost, case size or the soft-delete flag opens a
-- new version, valid from the source updated_at. History starts at the first build: bronze
-- keeps only the latest state.
SELECT
  product_id,
  product_name,
  category,
  subcategory,
  brand_id,
  unit_price,
  unit_cost,
  case_size,
  is_deleted,
  updated_at
FROM ${catalog}.${bronze_schema}.core_mdm_products
