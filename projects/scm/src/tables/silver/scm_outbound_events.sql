-- One row per outbound step of a DO: 1 STO created, 2 DO released, 3 pick start, 4 pick done,
-- 5 pack start, 6 pack done, 7 loaded, 8 goods issue, 9 departure, 10 arrival, 11 store GR.
SELECT
  event_id,
  do_id,
  step,
  event_ts
FROM ${catalog}.${bronze_schema}.scm_outbound_events
