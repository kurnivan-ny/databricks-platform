-- Safety incidents per location (store or DC), month, incident type and severity (phase 13.7): the
-- type and severity mix. One row per combination that occurred (no zero-fill, no hours: the rate
-- lives in fct_store_ops_safety_month). location_name is the store or DC name; DC rows have no
-- region.
SELECT
  CAST(date_trunc('MONTH', i.incident_date) AS DATE) AS month,
  i.location_type,
  i.location_id,
  COALESCE(s.store_name, d.dc_name, i.location_id) AS location_name,
  s.region,
  i.incident_type,
  i.severity,
  COUNT(1) AS incidents,
  SUM(i.lost_time_hours) AS lost_time_hours,
  SUM(CASE WHEN i.lost_time_hours > 0 THEN 1 ELSE 0 END) AS lost_time_cases,
  CAST(date_trunc('MONTH', i.incident_date) AS DATE) = CAST(date_trunc('MONTH', b.latest_date) AS DATE) AS is_current_month
FROM ${catalog}.${silver_schema}.store_ops_safety_incidents AS i
LEFT JOIN ${catalog}.${gold_schema}.dim_store AS s
  ON i.location_type = 'STORE' AND s.store_id = i.location_id AND s.is_current
LEFT JOIN ${catalog}.${gold_schema}.dim_dc AS d
  ON i.location_type = 'DC' AND d.dc_id = i.location_id
CROSS JOIN (SELECT MAX(work_date) AS latest_date FROM ${catalog}.${silver_schema}.store_ops_shifts) AS b
GROUP BY
  CAST(date_trunc('MONTH', i.incident_date) AS DATE), i.location_type, i.location_id,
  COALESCE(s.store_name, d.dc_name, i.location_id), s.region, i.incident_type, i.severity, b.latest_date
