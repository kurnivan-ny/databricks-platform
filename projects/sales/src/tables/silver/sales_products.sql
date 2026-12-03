-- One row per product from the POS master data (bronze merges changed rows by product_id).
-- Discontinued (soft-deleted) products stay so their past sales keep a category.
SELECT
  product_id,
  product_name,
  category,
  unit_price,
  unit_cost,
  is_deleted
FROM ${catalog}.${bronze_schema}.sales_pos_products
