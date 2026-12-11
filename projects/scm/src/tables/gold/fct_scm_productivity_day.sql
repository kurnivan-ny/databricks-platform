-- DC labour per DC, day, area (INBOUND / OUTBOUND) and brand: hours, units processed and cost,
-- on EVERY day from the first to the latest shift day (days without shifts are zeros), so each
-- day has a last-year row.
-- target_output_qty = hours x the month's target output per hour (scm.targets): the units the
-- team would have processed at target pace; productivity vs target = output / target output.
-- target_qty_day = the month's unit target for the DC and brand spread over the days of the
-- month, on OUTBOUND rows only (it is the target for units shipped); order achievement =
-- OUTBOUND output / target_qty_day.
-- manpower_cost is confidential (ABAC mask). No region: DC-level data.
WITH bounds AS (
  SELECT MIN(work_date) AS first_date, MAX(work_date) AS latest_date
  FROM ${catalog}.${silver_schema}.scm_manpower_shifts
),
spine AS (
  SELECT k.dc_id, k.area, k.brand_id, d.work_date
  FROM (SELECT DISTINCT dc_id, area, brand_id FROM ${catalog}.${silver_schema}.scm_manpower_shifts) AS k
  CROSS JOIN bounds AS b
  LATERAL VIEW explode(sequence(b.first_date, b.latest_date, INTERVAL 1 DAY)) d AS work_date
)
SELECT
  sp.work_date,
  CAST(date_trunc('MONTH', sp.work_date) AS DATE) AS month,
  sp.dc_id,
  sp.area,
  sp.brand_id,
  CAST(COALESCE(m.hours, 0) AS DOUBLE) AS hours,
  CAST(COALESCE(m.output_qty, 0) AS BIGINT) AS output_qty,
  CAST(COALESCE(m.cost, 0) AS DECIMAL(32, 2)) AS manpower_cost,
  CAST(COALESCE(m.hours, 0) * COALESCE(t.output_per_hour, 0) AS DOUBLE) AS target_output_qty,
  CAST(CASE WHEN sp.area = 'OUTBOUND'
            THEN COALESCE(t.target_qty, 0) / day(last_day(sp.work_date)) ELSE 0 END AS DOUBLE) AS target_qty_day,
  sp.work_date = b.latest_date AS is_latest,
  date_trunc('MONTH', sp.work_date) = date_trunc('MONTH', b.latest_date) AS is_current_month
FROM spine AS sp
CROSS JOIN bounds AS b
LEFT JOIN ${catalog}.${silver_schema}.scm_manpower_shifts AS m
  ON m.dc_id = sp.dc_id AND m.area = sp.area AND m.brand_id = sp.brand_id AND m.work_date = sp.work_date
LEFT JOIN ${catalog}.${silver_schema}.scm_targets AS t
  ON t.dc_id = sp.dc_id AND t.brand_id = sp.brand_id AND t.month = CAST(date_trunc('MONTH', sp.work_date) AS DATE)
