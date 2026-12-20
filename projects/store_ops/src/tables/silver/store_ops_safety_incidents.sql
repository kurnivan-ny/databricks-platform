-- One row per safety incident at a store or DC. employee_id (nullable) is a pseudonymous id, no
-- name. lost_time_hours = working hours lost to the incident (0 for a near miss).
SELECT
  incident_id,
  location_type,
  location_id,
  CAST(incident_date AS DATE) AS incident_date,
  incident_type,
  severity,
  employee_id,
  CAST(lost_time_hours AS DOUBLE) AS lost_time_hours
FROM ${catalog}.${bronze_schema}.store_ops_safety_incidents
