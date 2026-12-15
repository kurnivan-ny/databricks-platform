-- Product dimension for every domain (SCD Type 2): one row per product version.
-- unit_cost is confidential (ABAC column mask in PROD).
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
  is_deleted,
  valid_from,
  valid_to,
  is_current
FROM ${catalog}.${silver_schema}.core_products_history
