-- One row per service ticket. A ticket is written open and updated when resolved (with the
-- CSAT rating 1-5), so unresolved tickets have no resolved_at and no csat.
-- A ticket without a store (a source gap) books to the virtual store S900, as online sales do.
SELECT
  ticket_id,
  customer_id,
  COALESCE(store_id, 'S900') AS store_id,
  channel,
  reason,
  opened_at,
  CAST(opened_at AS DATE) AS opened_date,
  resolved_at,
  CAST(
    (unix_timestamp(resolved_at) - unix_timestamp(opened_at)) / 3600.0 AS DECIMAL(10, 2)
  ) AS resolution_hours,
  csat
FROM ${catalog}.${bronze_schema}.crm_service_tickets
