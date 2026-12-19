-- Product dimension for every domain (SCD Type 2): one row per product version.
-- unit_cost is confidential (ABAC column mask in PROD).
-- shelf_life_days: days until the product expires (NULL = does not expire); is_perishable = has one.
-- is_own_brand: private label. A brand attribute, so it is the brand's CURRENT value on every
-- version of the product (not versioned; a product that changes brand is a new version by brand_id).
SELECT
  p.product_id,
  p.product_name,
  p.category,
  p.subcategory,
  p.brand_id,
  COALESCE(b.is_own_brand, FALSE) AS is_own_brand,
  p.unit_price,
  p.unit_cost,
  p.case_size,
  p.shelf_life_days,
  p.shelf_life_days IS NOT NULL AS is_perishable,
  p.is_deleted,
  p.valid_from,
  p.valid_to,
  p.is_current
FROM ${catalog}.${silver_schema}.core_products_history AS p
LEFT JOIN ${catalog}.${silver_schema}.core_brands AS b ON b.brand_id = p.brand_id
