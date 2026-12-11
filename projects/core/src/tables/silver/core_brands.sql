-- One row per brand and the supplier that delivers it.
SELECT
  brand_id,
  brand_name,
  supplier_id
FROM ${catalog}.${bronze_schema}.core_mdm_brands
