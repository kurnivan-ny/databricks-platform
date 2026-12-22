-- Store staffing against demand per store, business day and hour of the day (phase 13.7).
-- One row per cell of the sales fact fct_sales_store_hour (STORE channel, every trading hour of
-- every store-day with receipts, a quiet hour is a row with 0 transactions). Staff time outside the
-- trading hours (stock work before opening, closing) is not in the fact.
--   scheduled_staff_hours  hours of the PLANNED shifts (every status) that fall inside the hour
--                          (a 13:00-21:00 shift adds 1.0 to each of its 8 hours; a shift starting at
--                          13:30 adds 0.5 to the 13:00 hour). Counts the people the rota promised.
--   present_staff_hours    the same for the ACTUAL times of WORKED shifts: who really was there
--   transactions           sale receipts of the hour (from the sales fact)
--   required_staff_hours   staff hours the receipts need = GREATEST(min cover, transactions / the
--                          standard of transactions per staff hour). PROPOSED STANDARDS, kept in
--                          catalog/kpis.yml (txn_per_staff_hour_standard) and in the metric view:
--                          1.2 transactions per staff hour (DATA-DERIVED PROPOSAL: median of the two best stores by
--                          receipts per scheduled staff hour, S004 1.21 and S002 1.13, 2025-01 to 2026-12; awaits
--                          business sign-off), at least 1 staff hour in every trading hour
--   gap_staff_hours        scheduled - required (positive = more staff than needed)
--   under_gap_hours / over_gap_hours   the negative and the positive part of the gap
--   understaffed_hours     1 when scheduled < required (store-hour counted as short of staff)
--   overstaffed_hours      1 when scheduled > 1.5 x required (50 % headroom allowed)
--   store_hours            1 per row: the denominator of the understaffed and overstaffed shares
-- DC shifts are joined out (stores only). A shift over midnight is split by the clock hour.
WITH shifts AS (
  SELECT
    sh.location_id AS store_id,
    sh.status,
    sh.planned_start,
    sh.planned_end,
    sh.actual_start,
    sh.actual_end
  FROM ${catalog}.${silver_schema}.store_ops_shifts AS sh
  JOIN ${catalog}.${gold_schema}.dim_store AS ds ON ds.store_id = sh.location_id AND ds.is_current
),
planned AS (
  SELECT
    store_id,
    CAST(slot AS DATE) AS business_date,
    HOUR(slot) AS hour,
    SUM(timestampdiff(SECOND, GREATEST(planned_start, slot), LEAST(planned_end, slot + INTERVAL 1 HOUR))) / 3600.0
      AS scheduled_staff_hours
  FROM shifts
  LATERAL VIEW explode(sequence(date_trunc('HOUR', planned_start), planned_end, INTERVAL 1 HOUR)) s AS slot
  WHERE planned_end > slot
  GROUP BY store_id, CAST(slot AS DATE), HOUR(slot)
),
present AS (
  SELECT
    store_id,
    CAST(slot AS DATE) AS business_date,
    HOUR(slot) AS hour,
    SUM(timestampdiff(SECOND, GREATEST(actual_start, slot), LEAST(actual_end, slot + INTERVAL 1 HOUR))) / 3600.0
      AS present_staff_hours
  FROM shifts
  LATERAL VIEW explode(sequence(date_trunc('HOUR', actual_start), actual_end, INTERVAL 1 HOUR)) s AS slot
  WHERE status = 'WORKED' AND actual_end > slot
  GROUP BY store_id, CAST(slot AS DATE), HOUR(slot)
),
cells AS (
  SELECT
    h.store_id,
    h.business_date,
    h.hour,
    h.region,
    h.weekday,
    h.transactions,
    h.net_sales,
    COALESCE(p.scheduled_staff_hours, 0.0) AS scheduled_staff_hours,
    COALESCE(w.present_staff_hours, 0.0) AS present_staff_hours,
    GREATEST(1.0, h.transactions / 1.2) AS required_staff_hours
  FROM ${catalog}.${gold_schema}.fct_sales_store_hour AS h
  LEFT JOIN planned AS p
    ON p.store_id = h.store_id AND p.business_date = h.business_date AND p.hour = h.hour
  LEFT JOIN present AS w
    ON w.store_id = h.store_id AND w.business_date = h.business_date AND w.hour = h.hour
  -- only stores that have shifts: a store without a rota would read as 100 % understaffed
  WHERE h.store_id IN (SELECT DISTINCT store_id FROM shifts)
    AND h.business_date >= (SELECT MIN(work_date) FROM ${catalog}.${silver_schema}.store_ops_shifts)
),
bounds AS (
  SELECT MAX(business_date) AS latest_date FROM cells
)
SELECT
  c.business_date AS work_date,
  CAST(date_trunc('MONTH', c.business_date) AS DATE) AS month,
  c.store_id,
  c.region,
  c.hour,
  c.weekday,
  CAST(c.transactions AS BIGINT) AS transactions,
  CAST(c.net_sales AS DECIMAL(18, 2)) AS net_sales,
  CAST(c.scheduled_staff_hours AS DOUBLE) AS scheduled_staff_hours,
  CAST(c.present_staff_hours AS DOUBLE) AS present_staff_hours,
  CAST(c.required_staff_hours AS DOUBLE) AS required_staff_hours,
  CAST(c.scheduled_staff_hours - c.required_staff_hours AS DOUBLE) AS gap_staff_hours,
  CAST(GREATEST(c.required_staff_hours - c.scheduled_staff_hours, 0.0) AS DOUBLE) AS under_gap_hours,
  CAST(GREATEST(c.scheduled_staff_hours - c.required_staff_hours, 0.0) AS DOUBLE) AS over_gap_hours,
  CAST(CASE WHEN c.scheduled_staff_hours < c.required_staff_hours THEN 1 ELSE 0 END AS BIGINT) AS understaffed_hours,
  CAST(CASE WHEN c.scheduled_staff_hours > 1.5 * c.required_staff_hours THEN 1 ELSE 0 END AS BIGINT) AS overstaffed_hours,
  CAST(1 AS BIGINT) AS store_hours,
  date_trunc('MONTH', c.business_date) = date_trunc('MONTH', b.latest_date) AS is_current_month
FROM cells AS c
CROSS JOIN bounds AS b
