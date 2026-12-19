-- One row per truck trip: one DC, goods issue day and transporter. fill_rate = loaded units /
-- capacity units (source contract). Round-trip distance in km.
SELECT
  trip_id,
  dc_id,
  CAST(trip_date AS DATE) AS trip_date,
  transporter_id,
  vehicle_type,
  capacity_units,
  CAST(capacity_m3 AS DOUBLE) AS capacity_m3,
  loaded_units,
  CAST(loaded_m3 AS DOUBLE) AS loaded_m3,
  stops,
  CAST(distance_km AS DOUBLE) AS distance_km,
  CAST(fill_rate AS DOUBLE) AS fill_rate
FROM ${catalog}.${bronze_schema}.scm_truck_trips
