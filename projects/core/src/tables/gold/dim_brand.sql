-- Brand dimension for every domain (core owns it): the brand and the supplier that delivers
-- it. Current state only. is_own_brand = private label (own brand).
SELECT
  b.brand_id,
  b.brand_name,
  b.supplier_id,
  s.supplier_name,
  b.is_own_brand
FROM ${catalog}.${silver_schema}.core_brands AS b
LEFT JOIN ${catalog}.${silver_schema}.core_suppliers AS s ON s.supplier_id = b.supplier_id
