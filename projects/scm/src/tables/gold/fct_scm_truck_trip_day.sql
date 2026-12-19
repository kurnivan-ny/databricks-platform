-- Truck trips per DC, transporter, vehicle type and trip day (the goods issue day): trips, stops,
-- loaded and capacity units and m3, distance and the trips under 60 % full. Only days with trips
-- have a row (no zero fill, no last year). Every ratio KPI is a ratio of two sums:
--   fill rate (units) = loaded_units / capacity_units, fill rate (m3) = loaded_m3 / capacity_m3,
--   average trip fill = fill_rate_sum / trips (each trip counts once), under 60 % = under_60_trips / trips.
-- No region (a DC serves several regions).
WITH bounds AS (
  SELECT MAX(trip_date) AS latest_date FROM ${catalog}.${silver_schema}.scm_truck_trips
)
SELECT
  t.trip_date,
  CAST(date_trunc('MONTH', t.trip_date) AS DATE) AS month,
  t.dc_id,
  t.transporter_id,
  t.vehicle_type,
  CAST(COUNT(1) AS BIGINT) AS trips,
  CAST(SUM(t.stops) AS BIGINT) AS stops,
  CAST(SUM(t.loaded_units) AS BIGINT) AS loaded_units,
  CAST(SUM(t.capacity_units) AS BIGINT) AS capacity_units,
  CAST(SUM(t.loaded_m3) AS DOUBLE) AS loaded_m3,
  CAST(SUM(t.capacity_m3) AS DOUBLE) AS capacity_m3,
  CAST(SUM(t.distance_km) AS DOUBLE) AS distance_km,
  CAST(SUM(t.fill_rate) AS DOUBLE) AS fill_rate_sum,
  CAST(SUM(CASE WHEN t.fill_rate < 0.6 THEN 1 ELSE 0 END) AS BIGINT) AS under_60_trips,
  date_trunc('MONTH', t.trip_date) = date_trunc('MONTH', b.latest_date) AS is_current_month
FROM ${catalog}.${silver_schema}.scm_truck_trips AS t
CROSS JOIN bounds AS b
GROUP BY t.trip_date, t.dc_id, t.transporter_id, t.vehicle_type, b.latest_date
