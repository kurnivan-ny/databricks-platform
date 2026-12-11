-- Store headcount, joiners, leavers and trainings per store and month, on EVERY month from the
-- first shift month to the latest (zero-filled), so each month has a last-year row.
-- No person-level data: employees are only counted. Stores only (a DC's staff are not counted).
--   headcount_avg   average number of employees on the payroll over the days of the month (to
--                   the latest data day in the current month): sum of employed days / days
--   headcount_end   employees on the payroll on the last day of the window
--   joiners         hired_at in the month;  leavers  left_at in the month
--   trainings_completed  courses completed in the month by the store's employees
-- Staff turnover (annualised) = leavers x 12 / headcount_avg, a ratio of sums in the metric view.
WITH bounds AS (
  SELECT
    CAST(date_trunc('MONTH', MIN(work_date)) AS DATE) AS first_month,
    MAX(work_date) AS latest_date
  FROM ${catalog}.${silver_schema}.store_ops_shifts
),
staff AS (
  SELECT e.employee_id, e.location_id AS store_id, e.hired_at, COALESCE(e.left_at, DATE '9999-12-31') AS left_at
  FROM ${catalog}.${silver_schema}.store_ops_employees AS e
  JOIN ${catalog}.${gold_schema}.dim_store AS ds ON ds.store_id = e.location_id AND ds.is_current
),
spine AS (
  SELECT
    k.store_id,
    CAST(m.month AS DATE) AS month,
    CAST(m.month AS DATE) AS window_start,
    LEAST(last_day(m.month), b.latest_date) AS window_end
  FROM (SELECT DISTINCT store_id FROM staff) AS k
  CROSS JOIN bounds AS b
  LATERAL VIEW explode(sequence(b.first_month, CAST(date_trunc('MONTH', b.latest_date) AS DATE), INTERVAL 1 MONTH)) m AS month
),
headcount AS (
  SELECT
    sp.store_id,
    sp.month,
    SUM(datediff(LEAST(s.left_at, sp.window_end), GREATEST(s.hired_at, sp.window_start)) + 1) AS headcount_days,
    SUM(CASE WHEN s.hired_at <= sp.window_end AND s.left_at >= sp.window_end THEN 1 ELSE 0 END) AS headcount_end,
    SUM(CASE WHEN s.hired_at BETWEEN sp.window_start AND sp.window_end THEN 1 ELSE 0 END) AS joiners,
    SUM(CASE WHEN s.left_at BETWEEN sp.window_start AND sp.window_end THEN 1 ELSE 0 END) AS leavers
  FROM spine AS sp
  JOIN staff AS s
    ON s.store_id = sp.store_id AND s.hired_at <= sp.window_end AND s.left_at >= sp.window_start
  GROUP BY sp.store_id, sp.month
),
trained AS (
  SELECT
    s.store_id,
    CAST(date_trunc('MONTH', t.completed_at) AS DATE) AS month,
    COUNT(1) AS trainings_completed
  FROM ${catalog}.${silver_schema}.store_ops_trainings AS t
  JOIN staff AS s ON s.employee_id = t.employee_id
  GROUP BY s.store_id, CAST(date_trunc('MONTH', t.completed_at) AS DATE)
)
SELECT
  sp.month,
  sp.store_id,
  d.region,
  CAST(COALESCE(h.headcount_days, 0) / (datediff(sp.window_end, sp.window_start) + 1) AS DOUBLE) AS headcount_avg,
  CAST(COALESCE(h.headcount_end, 0) AS BIGINT) AS headcount_end,
  CAST(COALESCE(h.joiners, 0) AS BIGINT) AS joiners,
  CAST(COALESCE(h.leavers, 0) AS BIGINT) AS leavers,
  CAST(COALESCE(t.trainings_completed, 0) AS BIGINT) AS trainings_completed,
  sp.month = CAST(date_trunc('MONTH', b.latest_date) AS DATE) AS is_current_month
FROM spine AS sp
CROSS JOIN bounds AS b
LEFT JOIN headcount AS h ON h.store_id = sp.store_id AND h.month = sp.month
LEFT JOIN trained AS t ON t.store_id = sp.store_id AND t.month = sp.month
LEFT JOIN ${catalog}.${gold_schema}.dim_store AS d ON d.store_id = sp.store_id AND d.is_current
