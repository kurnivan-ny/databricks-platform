-- One row per purchase order (INBOUND) and delivery order (OUTBOUND) with the hours between its
-- milestones, from the step events (the same events as fct_scm_journey_step_day, kept per order so a
-- percentile is possible). Cycle = first step to the last step of the process:
--   INBOUND   PO created (1) -> arrived at the DC (5) -> goods receipt at the DC (8)
--   OUTBOUND  STO created (1) -> goods issue (8) -> arrival at the store (10) -> store goods receipt (11)
-- Hours are empty until the milestone happened; cycle_hours is only filled for completed orders
-- (is_complete), so averages and percentiles cover finished orders. Inbound and outbound orders are
-- not linked one to one (a PO fills the DC, later DOs empty it), so end-to-end time is the sum of the
-- two process averages (see the metric view). region = the store's region (outbound only; inbound
-- has none, so a region-restricted user sees outbound only, as for DC-level facts elsewhere).
WITH inbound AS (
  SELECT
    p.po_id AS order_id,
    p.dc_id,
    p.supplier_id,
    MAX(CASE WHEN e.step = 1 THEN e.event_ts END) AS t_start,
    MAX(CASE WHEN e.step = 5 THEN e.event_ts END) AS t_mid,
    MAX(CASE WHEN e.step = 8 THEN e.event_ts END) AS t_end
  FROM ${catalog}.${silver_schema}.scm_purchase_orders AS p
  JOIN ${catalog}.${silver_schema}.scm_inbound_events AS e ON e.po_id = p.po_id
  GROUP BY p.po_id, p.dc_id, p.supplier_id
),
outbound AS (
  SELECT
    d.do_id AS order_id,
    o.dc_id,
    o.store_id,
    MAX(CASE WHEN e.step = 1 THEN e.event_ts END) AS t_start,
    MAX(CASE WHEN e.step = 8 THEN e.event_ts END) AS t_issue,
    MAX(CASE WHEN e.step = 10 THEN e.event_ts END) AS t_arrive,
    MAX(CASE WHEN e.step = 11 THEN e.event_ts END) AS t_end
  FROM ${catalog}.${silver_schema}.scm_delivery_orders AS d
  JOIN ${catalog}.${silver_schema}.scm_store_orders AS o ON o.sto_id = d.sto_id
  JOIN ${catalog}.${silver_schema}.scm_outbound_events AS e ON e.do_id = d.do_id
  GROUP BY d.do_id, o.dc_id, o.store_id
),
orders AS (
  SELECT
    'INBOUND' AS process,
    order_id,
    dc_id,
    CAST(NULL AS STRING) AS store_id,
    supplier_id,
    t_start,
    t_end IS NOT NULL AS is_complete,
    timestampdiff(SECOND, t_start, t_end) / 3600.0 AS cycle_hours,
    timestampdiff(SECOND, t_start, t_mid) / 3600.0 AS supplier_hours,
    timestampdiff(SECOND, t_mid, t_end) / 3600.0 AS dock_hours,
    CAST(NULL AS DOUBLE) AS dc_processing_hours,
    CAST(NULL AS DOUBLE) AS transit_hours,
    CAST(NULL AS DOUBLE) AS store_receiving_hours
  FROM inbound
  UNION ALL
  SELECT
    'OUTBOUND',
    order_id,
    dc_id,
    store_id,
    CAST(NULL AS STRING),
    t_start,
    t_end IS NOT NULL,
    timestampdiff(SECOND, t_start, t_end) / 3600.0,
    CAST(NULL AS DOUBLE),
    CAST(NULL AS DOUBLE),
    timestampdiff(SECOND, t_start, t_issue) / 3600.0,
    timestampdiff(SECOND, t_issue, t_arrive) / 3600.0,
    timestampdiff(SECOND, t_arrive, t_end) / 3600.0
  FROM outbound
),
bounds AS (
  SELECT MAX(CAST(t_start AS DATE)) AS latest_date FROM orders
)
SELECT
  o.process,
  o.order_id,
  o.dc_id,
  o.store_id,
  o.supplier_id,
  s.region AS region,
  CAST(o.t_start AS DATE) AS start_date,
  CAST(date_trunc('MONTH', o.t_start) AS DATE) AS month,
  o.is_complete,
  CAST(CASE WHEN o.is_complete THEN o.cycle_hours END AS DOUBLE) AS cycle_hours,
  CAST(o.supplier_hours AS DOUBLE) AS supplier_hours,
  CAST(o.dock_hours AS DOUBLE) AS dock_hours,
  CAST(o.dc_processing_hours AS DOUBLE) AS dc_processing_hours,
  CAST(o.transit_hours AS DOUBLE) AS transit_hours,
  CAST(o.store_receiving_hours AS DOUBLE) AS store_receiving_hours,
  date_trunc('MONTH', o.t_start) = date_trunc('MONTH', b.latest_date) AS is_current_month
FROM orders AS o
CROSS JOIN bounds AS b
LEFT JOIN ${catalog}.${gold_schema}.dim_store AS s ON s.store_id = o.store_id AND s.is_current
