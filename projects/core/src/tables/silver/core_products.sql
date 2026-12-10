-- One row per product from the master data (bronze merges changed rows by product_id).
-- Discontinued (soft-deleted) products stay so their past sales keep a category.
SELECT
  product_id,
  product_name,
  category,
  subcategory,
  brand_id,
  unit_price,
  unit_cost,
  case_size,
  is_deleted
FROM ${catalog}.${bronze_schema}.core_mdm_products
