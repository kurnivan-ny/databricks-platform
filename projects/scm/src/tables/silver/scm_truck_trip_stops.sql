-- One row per stop of a truck trip: the delivery order (store) and the units loaded for it.
SELECT
  trip_id,
  stop_no,
  do_id,
  store_id,
  units_loaded
FROM ${catalog}.${bronze_schema}.scm_truck_trip_stops
