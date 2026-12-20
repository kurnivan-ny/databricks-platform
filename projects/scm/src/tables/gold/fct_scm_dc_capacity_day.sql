-- DC capacity use per DC and working day (a day with DC labour rows): units handled = units
-- processed by the DC labour (INBOUND received + OUTBOUND shipped, incl. online orders shipped from the
-- DC; scm.manpower_shifts) against the capacity of the day's month (scm.dc_capacity, units a day).
-- Only days whose month has a capacity row are kept, so every ratio has its capacity.
-- over_90_day / over_100_day flag the day (1/0) so days over a share of capacity add up.
-- No region (DC-level), no last year.
WITH daily AS (
  SELECT
    dc_id,
    work_date,
    SUM(CASE WHEN area = 'INBOUND' THEN output_qty ELSE 0 END) AS inbound_units,
    SUM(CASE WHEN area = 'OUTBOUND' THEN output_qty ELSE 0 END) AS outbound_units
  FROM ${catalog}.${silver_schema}.scm_manpower_shifts
  GROUP BY dc_id, work_date
),
bounds AS (
  SELECT MAX(work_date) AS latest_date FROM daily
)
SELECT
  d.work_date,
  CAST(date_trunc('MONTH', d.work_date) AS DATE) AS month,
  d.dc_id,
  CAST(d.inbound_units AS BIGINT) AS inbound_units,
  CAST(d.outbound_units AS BIGINT) AS outbound_units,
  CAST(d.inbound_units + d.outbound_units AS BIGINT) AS units_handled,
  CAST(c.capacity_units_day AS BIGINT) AS capacity_units,
  CAST(c.pallet_positions AS BIGINT) AS pallet_positions,
  CAST(1 AS BIGINT) AS capacity_days,
  CAST(CASE WHEN d.inbound_units + d.outbound_units > 0.9 * c.capacity_units_day THEN 1 ELSE 0 END AS BIGINT) AS over_90_day,
  CAST(CASE WHEN d.inbound_units + d.outbound_units > c.capacity_units_day THEN 1 ELSE 0 END AS BIGINT) AS over_100_day,
  d.work_date = b.latest_date AS is_latest,
  date_trunc('MONTH', d.work_date) = date_trunc('MONTH', b.latest_date) AS is_current_month
FROM daily AS d
CROSS JOIN bounds AS b
JOIN ${catalog}.${silver_schema}.scm_dc_capacity AS c
  ON c.dc_id = d.dc_id AND c.capacity_month = CAST(date_trunc('MONTH', d.work_date) AS DATE)
