-- One row per brand, the supplier that delivers it and whether it is a private label.
SELECT
  brand_id,
  brand_name,
  supplier_id,
  COALESCE(is_own_brand, FALSE) AS is_own_brand
FROM ${catalog}.${bronze_schema}.core_mdm_brands
