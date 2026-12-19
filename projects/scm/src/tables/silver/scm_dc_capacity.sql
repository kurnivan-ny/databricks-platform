-- One row per DC and month: the units the DC can handle a day and its pallet positions.
SELECT
  dc_id,
  CAST(capacity_month AS DATE) AS capacity_month,
  capacity_units_day,
  pallet_positions
FROM ${catalog}.${bronze_schema}.scm_dc_capacity
