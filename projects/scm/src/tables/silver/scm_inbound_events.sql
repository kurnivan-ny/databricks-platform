-- One row per inbound step of a PO: 1 created, 2 released, 3 confirmed, 4 shipped, 5 arrived
-- at the DC, 6 unloading, 7 quality check, 8 goods receipt. qty is set on steps 2, 5 and 7.
SELECT
  event_id,
  po_id,
  step,
  event_ts,
  qty
FROM ${catalog}.${bronze_schema}.scm_inbound_events
