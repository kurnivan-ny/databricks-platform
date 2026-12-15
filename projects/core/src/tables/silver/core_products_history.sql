-- Product master data as SCD Type 2 (write: scd2): one row per product version. A change in
-- name, category, subcategory, brand, price, cost, case size, shelf life or the soft-delete flag
-- opens a new version (a shelf-life change alters when stock expires, so scrap and expiry are
-- judged against the shelf life valid at the time), valid from the source updated_at. History starts at the first build: bronze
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
  shelf_life_days,
  is_deleted,
  updated_at
FROM ${catalog}.${bronze_schema}.core_mdm_products
