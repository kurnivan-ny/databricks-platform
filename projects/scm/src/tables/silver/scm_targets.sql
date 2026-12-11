-- Monthly DC targets per brand: units to ship, output per hour, budget and capacity.
SELECT
  dc_id,
  brand_id,
  CAST(month AS DATE) AS month,
  target_qty,
  CAST(output_per_hour AS DOUBLE) AS output_per_hour,
  CAST(budget AS DECIMAL(14, 2)) AS budget,
  capacity_units
FROM ${catalog}.${bronze_schema}.scm_targets
