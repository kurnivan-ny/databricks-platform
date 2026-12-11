-- Step events of the inbound (PO) and outbound (DO) processes per process, step, DC and day of
-- the event: how many happened, the hours since the previous step of the same order and how
-- many took longer than the SLA for that step (scm.sla: target hours since the previous step).
-- Step 1 has no previous step, so it counts as an event but not as a timed event.
-- Shows where time is lost along the process. No region (DC-level) and no last year.
WITH names AS (
  SELECT * FROM VALUES
    ('INBOUND', 1, 'PO created'), ('INBOUND', 2, 'Released to supplier'),
    ('INBOUND', 3, 'Confirmed'), ('INBOUND', 4, 'Shipped'), ('INBOUND', 5, 'Arrived at DC'),
    ('INBOUND', 6, 'Unloading'), ('INBOUND', 7, 'Quality check'), ('INBOUND', 8, 'Goods receipt'),
    ('OUTBOUND', 1, 'STO created'), ('OUTBOUND', 2, 'DO released'), ('OUTBOUND', 3, 'Pick start'),
    ('OUTBOUND', 4, 'Pick done'), ('OUTBOUND', 5, 'Pack start'), ('OUTBOUND', 6, 'Pack done'),
    ('OUTBOUND', 7, 'Loaded'), ('OUTBOUND', 8, 'Goods issue'), ('OUTBOUND', 9, 'Departure'),
    ('OUTBOUND', 10, 'Arrival at store'), ('OUTBOUND', 11, 'Store goods receipt')
    AS names(process, step, step_name)
),
events AS (
  SELECT 'INBOUND' AS process, p.dc_id, e.po_id AS order_id, e.step, e.event_ts
  FROM ${catalog}.${silver_schema}.scm_inbound_events AS e
  JOIN ${catalog}.${silver_schema}.scm_purchase_orders AS p ON p.po_id = e.po_id
  UNION ALL
  SELECT 'OUTBOUND' AS process, o.dc_id, e.do_id AS order_id, e.step, e.event_ts
  FROM ${catalog}.${silver_schema}.scm_outbound_events AS e
  JOIN ${catalog}.${silver_schema}.scm_delivery_orders AS d ON d.do_id = e.do_id
  JOIN ${catalog}.${silver_schema}.scm_store_orders AS o ON o.sto_id = d.sto_id
),
timed AS (
  SELECT
    process,
    dc_id,
    step,
    CAST(event_ts AS DATE) AS event_date,
    timestampdiff(SECOND, lag(event_ts) OVER (PARTITION BY process, order_id ORDER BY step), event_ts)
      / 3600.0 AS hours_since_prev
  FROM events
)
SELECT
  t.event_date,
  CAST(date_trunc('MONTH', t.event_date) AS DATE) AS month,
  t.process,
  t.step,
  concat(lpad(CAST(t.step AS STRING), 2, '0'), ' ', n.step_name) AS step_label,
  t.dc_id,
  CAST(COUNT(1) AS BIGINT) AS step_events,
  CAST(COUNT(t.hours_since_prev) AS BIGINT) AS timed_events,
  CAST(COALESCE(SUM(t.hours_since_prev), 0) AS DOUBLE) AS hours_sum,
  CAST(COALESCE(SUM(CASE WHEN t.hours_since_prev IS NOT NULL THEN s.target_hours END), 0) AS DOUBLE) AS target_hours_sum,
  CAST(SUM(CASE WHEN t.hours_since_prev > s.target_hours THEN 1 ELSE 0 END) AS BIGINT) AS over_sla_events
FROM timed AS t
LEFT JOIN names AS n ON n.process = t.process AND n.step = t.step
LEFT JOIN ${catalog}.${silver_schema}.scm_sla AS s ON s.process = t.process AND s.step = t.step
GROUP BY t.event_date, t.process, t.step, n.step_name, t.dc_id
