-- Product master data as SCD Type 2 (write: scd2): one row per product version. A change in
-- name, category, price, cost or the soft-delete flag opens a new version, valid from the
-- source updated_at. History starts at the first build: bronze keeps only the latest state.
SELECT
  product_id,
  product_name,
  category,
  unit_price,
  unit_cost,
  is_deleted,
  updated_at
FROM ${catalog}.${bronze_schema}.sales_pos_products
