-- Target hours since the previous step, per process (INBOUND, OUTBOUND, FULFILMENT) and step.
SELECT
  process,
  step,
  CAST(target_hours AS DOUBLE) AS target_hours,
  valid_from
FROM ${catalog}.${bronze_schema}.scm_sla
