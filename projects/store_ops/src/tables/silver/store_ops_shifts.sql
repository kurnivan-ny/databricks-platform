-- One row per employee shift (store and DC). Planned and actual times are local timestamps;
-- the actual times are empty for ABSENT and SICK. overtime_hours are already inside the actual
-- end time (the shift ends later) and are paid at 1.5x.
SELECT
  shift_id,
  employee_id,
  location_id,
  CAST(work_date AS DATE) AS work_date,
  CAST(planned_start AS TIMESTAMP) AS planned_start,
  CAST(planned_end AS TIMESTAMP) AS planned_end,
  CAST(actual_start AS TIMESTAMP) AS actual_start,
  CAST(actual_end AS TIMESTAMP) AS actual_end,
  status,
  CAST(overtime_hours AS DOUBLE) AS overtime_hours
FROM ${catalog}.${bronze_schema}.store_ops_shifts
