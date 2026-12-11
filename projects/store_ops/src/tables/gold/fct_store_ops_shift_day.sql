-- Store shifts per store, role and work day: scheduled against worked hours, absence, lateness,
-- overtime and labour cost. One row for every store and role that has shifts, on EVERY day from
-- the first to the latest shift day (days without shifts, e.g. a closed store, are zeros), so each
-- day has a last-year row to compare with.
-- Only keys, additive measures and region live here: store attributes come from core's
-- dim_store through the metric-view join; region stays on the fact because the ABAC row filter
-- works per table. Stores only: DC shifts (hr.shifts of a DC) are joined out; DC labour comes
-- from the scm project (scm.manpower_shifts).
-- Definitions (per shift):
--   scheduled_hours  planned_end - planned_start (every status)
--   worked_hours     actual_end - actual_start (WORKED; includes overtime, excludes a late start)
--   on_plan_hours    worked time inside the planned window (no late start, no overtime)
--   overtime_hours   hours worked after the planned end
--   paid_hours       worked_hours + 0.5 x overtime_hours (overtime is paid at 1.5x)
--   labour_cost      paid_hours x the employee's hourly rate (confidential), 4 decimals so a
--                    month adds up to the source STAFF expense to the cent (finance reconciles it)
--   late shift       WORKED with actual_start after planned_start
--   missed shift     ABSENT or SICK
-- The rate is the employee's current rate (the source keeps no rate history; it never changes).
WITH bounds AS (
  SELECT MIN(work_date) AS first_date, MAX(work_date) AS latest_date
  FROM ${catalog}.${silver_schema}.store_ops_shifts
),
shifts AS (
  SELECT
    sh.location_id AS store_id,
    e.role,
    sh.work_date,
    sh.status,
    timestampdiff(SECOND, sh.planned_start, sh.planned_end) / 3600.0 AS scheduled_hours,
    CASE WHEN sh.status = 'WORKED'
         THEN timestampdiff(SECOND, sh.actual_start, sh.actual_end) / 3600.0 ELSE 0.0 END AS worked_hours,
    CASE WHEN sh.status = 'WORKED'
         THEN GREATEST(0.0, timestampdiff(SECOND, GREATEST(sh.actual_start, sh.planned_start),
                                          LEAST(sh.actual_end, sh.planned_end)) / 3600.0)
         ELSE 0.0 END AS on_plan_hours,
    CASE WHEN sh.status = 'WORKED' THEN sh.overtime_hours ELSE 0.0 END AS overtime_hours,
    CASE WHEN sh.status = 'WORKED' AND sh.actual_start > sh.planned_start
         THEN timestampdiff(SECOND, sh.planned_start, sh.actual_start) / 60.0 ELSE 0.0 END AS late_minutes,
    CAST(e.hourly_rate AS DOUBLE) AS rate_per_hour
  FROM ${catalog}.${silver_schema}.store_ops_shifts AS sh
  JOIN ${catalog}.${silver_schema}.store_ops_employees AS e ON e.employee_id = sh.employee_id
  JOIN ${catalog}.${gold_schema}.dim_store AS ds ON ds.store_id = sh.location_id AND ds.is_current
),
per_day AS (
  SELECT
    store_id,
    role,
    work_date,
    COUNT(1) AS scheduled_shifts,
    SUM(CASE WHEN status = 'WORKED' THEN 1 ELSE 0 END) AS worked_shifts,
    SUM(CASE WHEN status = 'ABSENT' THEN 1 ELSE 0 END) AS absent_shifts,
    SUM(CASE WHEN status = 'SICK' THEN 1 ELSE 0 END) AS sick_shifts,
    SUM(CASE WHEN late_minutes > 0 THEN 1 ELSE 0 END) AS late_shifts,
    SUM(late_minutes) AS late_minutes,
    SUM(CASE WHEN overtime_hours > 0 THEN 1 ELSE 0 END) AS overtime_shifts,
    SUM(scheduled_hours) AS scheduled_hours,
    SUM(worked_hours) AS worked_hours,
    SUM(on_plan_hours) AS on_plan_hours,
    SUM(overtime_hours) AS overtime_hours,
    SUM(worked_hours + 0.5 * overtime_hours) AS paid_hours,
    SUM((worked_hours + 0.5 * overtime_hours) * rate_per_hour) AS labour_cost
  FROM shifts
  GROUP BY store_id, role, work_date
),
spine AS (
  SELECT k.store_id, k.role, d.work_date
  FROM (SELECT DISTINCT store_id, role FROM shifts) AS k
  CROSS JOIN bounds AS b
  LATERAL VIEW explode(sequence(b.first_date, b.latest_date, INTERVAL 1 DAY)) d AS work_date
)
SELECT
  sp.work_date,
  CAST(date_trunc('MONTH', sp.work_date) AS DATE) AS month,
  sp.store_id,
  s.region,
  sp.role,
  CAST(COALESCE(p.scheduled_shifts, 0) AS BIGINT) AS scheduled_shifts,
  CAST(COALESCE(p.worked_shifts, 0) AS BIGINT) AS worked_shifts,
  CAST(COALESCE(p.absent_shifts, 0) AS BIGINT) AS absent_shifts,
  CAST(COALESCE(p.sick_shifts, 0) AS BIGINT) AS sick_shifts,
  CAST(COALESCE(p.late_shifts, 0) AS BIGINT) AS late_shifts,
  CAST(COALESCE(p.late_minutes, 0) AS DOUBLE) AS late_minutes,
  CAST(COALESCE(p.overtime_shifts, 0) AS BIGINT) AS overtime_shifts,
  CAST(COALESCE(p.scheduled_hours, 0) AS DOUBLE) AS scheduled_hours,
  CAST(COALESCE(p.worked_hours, 0) AS DOUBLE) AS worked_hours,
  CAST(COALESCE(p.on_plan_hours, 0) AS DOUBLE) AS on_plan_hours,
  CAST(COALESCE(p.overtime_hours, 0) AS DOUBLE) AS overtime_hours,
  CAST(COALESCE(p.paid_hours, 0) AS DOUBLE) AS paid_hours,
  CAST(COALESCE(p.labour_cost, 0) AS DECIMAL(18, 4)) AS labour_cost,
  sp.work_date = b.latest_date AS is_latest,
  date_trunc('MONTH', sp.work_date) = date_trunc('MONTH', b.latest_date) AS is_current_month
FROM spine AS sp
CROSS JOIN bounds AS b
LEFT JOIN per_day AS p
  ON p.store_id = sp.store_id AND p.role = sp.role AND p.work_date = sp.work_date
LEFT JOIN ${catalog}.${gold_schema}.dim_store AS s ON s.store_id = sp.store_id AND s.is_current
