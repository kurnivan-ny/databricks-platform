-- One row per distribution centre. regions (the store regions it serves) is flattened to
-- text because the source column is an array.
SELECT
  dc_id,
  dc_name,
  city,
  concat_ws(', ', regions) AS regions,
  capacity_units_day
FROM ${catalog}.${bronze_schema}.core_mdm_distribution_centers
