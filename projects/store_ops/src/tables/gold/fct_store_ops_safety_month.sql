-- Safety incidents per location (store or DC) and month, zero-filled from the first shift month to
-- the latest (phase 13.7), with the hours worked for the incident rate.
--   incidents          all incidents (near misses included)
--   near_misses / minor_incidents / moderate_incidents / severe_incidents   by severity
--   lost_time_cases    incidents with lost_time_hours > 0
--   lost_time_hours    working hours lost
--   hours_worked       hours worked by the store's staff in the month (fct_store_ops_shift_day,
--                      WORKED). DC rows carry 0: DC hours belong to the scm project and are not read
--                      here, so the rate is a store rate (see the metric view)
-- Incident rate = incidents x 200,000 / hours worked (the OSHA standard: 100 full-time staff for a
-- year); the metric view uses store rows only. Region is the store's region; DC rows have none.
-- location_name = store or DC name, so one dimension serves both.
WITH bounds AS (
  SELECT
    CAST(date_trunc('MONTH', LEAST(MIN(work_date), (SELECT MIN(incident_date) FROM ${catalog}.${silver_schema}.store_ops_safety_incidents))) AS DATE) AS first_month,
    MAX(work_date) AS latest_date
  FROM ${catalog}.${silver_schema}.store_ops_shifts
),
locations AS (
  SELECT 'STORE' AS location_type, store_id AS location_id, store_name AS location_name, region
  FROM ${catalog}.${gold_schema}.dim_store WHERE is_current
  UNION ALL
  SELECT 'DC', dc_id, dc_name, CAST(NULL AS STRING)
  FROM ${catalog}.${gold_schema}.dim_dc
),
incidents AS (
  SELECT
    location_type,
    location_id,
    CAST(date_trunc('MONTH', incident_date) AS DATE) AS month,
    COUNT(1) AS incidents,
    SUM(CASE WHEN severity = 'NEAR_MISS' THEN 1 ELSE 0 END) AS near_misses,
    SUM(CASE WHEN severity = 'MINOR' THEN 1 ELSE 0 END) AS minor_incidents,
    SUM(CASE WHEN severity = 'MODERATE' THEN 1 ELSE 0 END) AS moderate_incidents,
    SUM(CASE WHEN severity = 'SEVERE' THEN 1 ELSE 0 END) AS severe_incidents,
    SUM(CASE WHEN lost_time_hours > 0 THEN 1 ELSE 0 END) AS lost_time_cases,
    SUM(lost_time_hours) AS lost_time_hours
  FROM ${catalog}.${silver_schema}.store_ops_safety_incidents
  GROUP BY location_type, location_id, CAST(date_trunc('MONTH', incident_date) AS DATE)
),
hours AS (
  SELECT store_id AS location_id, month, SUM(worked_hours) AS hours_worked
  FROM ${catalog}.${gold_schema}.fct_store_ops_shift_day
  GROUP BY store_id, month
),
spine AS (
  SELECT l.location_type, l.location_id, l.location_name, l.region, CAST(m.month AS DATE) AS month
  FROM locations AS l
  CROSS JOIN bounds AS b
  LATERAL VIEW explode(sequence(b.first_month, CAST(date_trunc('MONTH', b.latest_date) AS DATE), INTERVAL 1 MONTH)) m AS month
)
SELECT
  sp.month,
  sp.location_type,
  sp.location_id,
  sp.location_name,
  sp.region,
  CAST(COALESCE(i.incidents, 0) AS BIGINT) AS incidents,
  CAST(COALESCE(i.near_misses, 0) AS BIGINT) AS near_misses,
  CAST(COALESCE(i.minor_incidents, 0) AS BIGINT) AS minor_incidents,
  CAST(COALESCE(i.moderate_incidents, 0) AS BIGINT) AS moderate_incidents,
  CAST(COALESCE(i.severe_incidents, 0) AS BIGINT) AS severe_incidents,
  CAST(COALESCE(i.lost_time_cases, 0) AS BIGINT) AS lost_time_cases,
  CAST(COALESCE(i.lost_time_hours, 0) AS DOUBLE) AS lost_time_hours,
  CAST(COALESCE(h.hours_worked, 0) AS DOUBLE) AS hours_worked,
  sp.month = CAST(date_trunc('MONTH', b.latest_date) AS DATE) AS is_current_month
FROM spine AS sp
CROSS JOIN bounds AS b
LEFT JOIN incidents AS i ON i.location_type = sp.location_type AND i.location_id = sp.location_id AND i.month = sp.month
LEFT JOIN hours AS h ON sp.location_type = 'STORE' AND h.location_id = sp.location_id AND h.month = sp.month
