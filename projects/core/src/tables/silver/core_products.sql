-- One row per product from the master data (bronze merges changed rows by product_id).
-- Discontinued (soft-deleted) products stay so their past sales keep a category.
-- shelf_life_days: days until the product expires (NULL = does not expire); is_perishable = has one.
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
  shelf_life_days IS NOT NULL AS is_perishable,
  is_deleted
FROM ${catalog}.${bronze_schema}.core_mdm_products
