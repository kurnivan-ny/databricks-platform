-- Product dimension for every domain (SCD Type 2): one row per product version.
-- unit_cost is confidential (ABAC column mask in PROD).
SELECT
  product_id,
  product_name,
  category,
  unit_price,
  unit_cost,
  is_deleted,
  valid_from,
  valid_to,
  is_current
FROM ${catalog}.${silver_schema}.core_products_history
