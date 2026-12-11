-- One row per DC, day, area (INBOUND / OUTBOUND) and brand: hours worked, units processed, cost.
SELECT
  dc_id,
  work_date,
  area,
  brand_id,
  CAST(hours AS DOUBLE) AS hours,
  output_qty,
  CAST(cost AS DECIMAL(12, 2)) AS cost
FROM ${catalog}.${bronze_schema}.scm_manpower_shifts
