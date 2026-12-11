-- Delivery orders (DC to store) per DC, store, transporter and order day, from the day the
-- store order (STO) was created. One row for every combination that has delivery orders, on
-- EVERY day from the first to the latest order day (days without orders are zeros), so each
-- day has a last-year row to compare with.
-- Only keys, additive measures and region live here: store, DC and transporter attributes
-- come from core's dim_store / dim_dc / dim_transporter through the metric-view joins; region
-- stays on the fact because the ABAC row filter works per table.
-- Every ratio KPI is a ratio of two sums; its denominator is a separate column:
--   issued_dos         DOs with a goods issue          (fill rate, outbound lead time, on time)
--   arrived_dos        DOs that arrived at the store   (delivery on time)
--   gr_dos             DOs the store has received      (store OTIF, perfect order, transit)
--   pod_due_dos        issued 5+ days before the latest day, so a proof of delivery is due
-- on-time outbound = issued within the OUTBOUND SLA hours (sum of steps 1-8 in scm.sla);
-- on-time delivery = arrival (ata) no later than the planned arrival (eta);
-- in full = store received quantity >= shipped quantity; perfect = OTIF and no store feedback.
-- aged_open_dos = DOs not issued 3+ days after the STO (a snapshot of the latest day).
WITH bounds AS (
  SELECT MIN(CAST(ordered_at AS DATE)) AS first_date, MAX(CAST(ordered_at AS DATE)) AS latest_date
  FROM ${catalog}.${silver_schema}.scm_store_orders
),
sla AS (
  SELECT COALESCE(SUM(target_hours), 0) AS outbound_sla_hours
  FROM ${catalog}.${silver_schema}.scm_sla
  WHERE process = 'OUTBOUND' AND step <= 8
),
lines AS (
  SELECT
    do_id,
    SUM(ordered_qty) AS ordered_qty,
    SUM(COALESCE(shipped_qty, 0)) AS shipped_qty,
    SUM(COALESCE(received_qty, 0)) AS received_qty
  FROM ${catalog}.${silver_schema}.scm_do_lines
  GROUP BY do_id
),
feedback AS (
  SELECT DISTINCT do_id FROM ${catalog}.${silver_schema}.scm_store_feedback
),
dos AS (
  SELECT
    o.dc_id,
    o.store_id,
    COALESCE(d.transporter_id, 'NONE') AS transporter_id,
    CAST(o.ordered_at AS DATE) AS order_date,
    COALESCE(l.ordered_qty, 0) AS ordered_qty,
    COALESCE(l.shipped_qty, 0) AS shipped_qty,
    COALESCE(l.received_qty, 0) AS received_qty,
    d.gi_at IS NOT NULL AS issued,
    d.ata IS NOT NULL AS arrived,
    d.store_gr_at IS NOT NULL AS received,
    d.ata <= d.eta AS on_time,
    timestampdiff(SECOND, o.ordered_at, d.gi_at) / 3600.0 AS outbound_hours,
    timestampdiff(SECOND, d.gi_at, d.store_gr_at) / 3600.0 AS transit_hours,
    d.store_gr_at IS NOT NULL AND d.pod_back_at IS NOT NULL AS pod_back,
    CAST(d.gi_at AS DATE) AS gi_date,
    f.do_id IS NOT NULL AS has_feedback,
    COALESCE(d.transport_cost, 0) AS transport_cost
  FROM ${catalog}.${silver_schema}.scm_delivery_orders AS d
  JOIN ${catalog}.${silver_schema}.scm_store_orders AS o ON o.sto_id = d.sto_id
  LEFT JOIN lines AS l ON l.do_id = d.do_id
  LEFT JOIN feedback AS f ON f.do_id = d.do_id
),
per_day AS (
  SELECT
    x.dc_id,
    x.store_id,
    x.transporter_id,
    x.order_date,
    COUNT(1) AS do_count,
    SUM(x.ordered_qty) AS ordered_qty,
    SUM(CASE WHEN x.issued THEN x.ordered_qty ELSE 0 END) AS ordered_qty_issued,
    SUM(x.shipped_qty) AS shipped_qty,
    SUM(CASE WHEN x.received THEN x.received_qty ELSE 0 END) AS received_qty,
    SUM(CASE WHEN x.issued THEN 1 ELSE 0 END) AS issued_dos,
    SUM(CASE WHEN x.issued THEN x.outbound_hours ELSE 0 END) AS outbound_hours_sum,
    SUM(CASE WHEN x.issued AND x.outbound_hours <= s.outbound_sla_hours THEN 1 ELSE 0 END) AS outbound_on_time_dos,
    SUM(CASE WHEN x.arrived THEN 1 ELSE 0 END) AS arrived_dos,
    SUM(CASE WHEN x.arrived AND x.on_time THEN 1 ELSE 0 END) AS on_time_dos,
    SUM(CASE WHEN x.received THEN 1 ELSE 0 END) AS gr_dos,
    SUM(CASE WHEN x.received AND x.arrived AND x.on_time AND x.received_qty >= x.shipped_qty THEN 1 ELSE 0 END) AS otif_dos,
    SUM(CASE WHEN x.received AND x.arrived AND x.on_time AND x.received_qty >= x.shipped_qty
              AND NOT x.has_feedback THEN 1 ELSE 0 END) AS perfect_dos,
    SUM(CASE WHEN x.has_feedback THEN 1 ELSE 0 END) AS feedback_dos,
    SUM(CASE WHEN x.received THEN x.transit_hours ELSE 0 END) AS transit_hours_sum,
    SUM(CASE WHEN x.issued THEN x.transport_cost ELSE 0 END) AS transport_cost,
    SUM(CASE WHEN x.issued AND x.gi_date <= date_sub(b.latest_date, 5) THEN 1 ELSE 0 END) AS pod_due_dos,
    SUM(CASE WHEN x.issued AND x.gi_date <= date_sub(b.latest_date, 5) AND x.pod_back THEN 1 ELSE 0 END) AS pod_complete_dos,
    SUM(CASE WHEN NOT x.issued AND x.order_date <= date_sub(b.latest_date, 3) THEN 1 ELSE 0 END) AS aged_open_dos,
    SUM(CASE WHEN NOT x.issued THEN x.ordered_qty ELSE 0 END) AS outstanding_qty
  FROM dos AS x
  CROSS JOIN sla AS s
  CROSS JOIN bounds AS b
  GROUP BY x.dc_id, x.store_id, x.transporter_id, x.order_date
),
spine AS (
  SELECT k.dc_id, k.store_id, k.transporter_id, d.order_date
  FROM (SELECT DISTINCT dc_id, store_id, transporter_id FROM dos) AS k
  CROSS JOIN bounds AS b
  LATERAL VIEW explode(sequence(b.first_date, b.latest_date, INTERVAL 1 DAY)) d AS order_date
)
SELECT
  sp.order_date,
  CAST(date_trunc('MONTH', sp.order_date) AS DATE) AS month,
  sp.dc_id,
  sp.store_id,
  s.region,
  sp.transporter_id,
  CAST(COALESCE(p.do_count, 0) AS BIGINT) AS do_count,
  CAST(COALESCE(p.ordered_qty, 0) AS BIGINT) AS ordered_qty,
  CAST(COALESCE(p.ordered_qty_issued, 0) AS BIGINT) AS ordered_qty_issued,
  CAST(COALESCE(p.shipped_qty, 0) AS BIGINT) AS shipped_qty,
  CAST(COALESCE(p.received_qty, 0) AS BIGINT) AS received_qty,
  CAST(COALESCE(p.issued_dos, 0) AS BIGINT) AS issued_dos,
  CAST(COALESCE(p.outbound_hours_sum, 0) AS DOUBLE) AS outbound_hours_sum,
  CAST(COALESCE(p.outbound_on_time_dos, 0) AS BIGINT) AS outbound_on_time_dos,
  CAST(COALESCE(p.arrived_dos, 0) AS BIGINT) AS arrived_dos,
  CAST(COALESCE(p.on_time_dos, 0) AS BIGINT) AS on_time_dos,
  CAST(COALESCE(p.gr_dos, 0) AS BIGINT) AS gr_dos,
  CAST(COALESCE(p.otif_dos, 0) AS BIGINT) AS otif_dos,
  CAST(COALESCE(p.perfect_dos, 0) AS BIGINT) AS perfect_dos,
  CAST(COALESCE(p.feedback_dos, 0) AS BIGINT) AS feedback_dos,
  CAST(COALESCE(p.transit_hours_sum, 0) AS DOUBLE) AS transit_hours_sum,
  CAST(COALESCE(p.transport_cost, 0) AS DECIMAL(32, 2)) AS transport_cost,
  CAST(COALESCE(p.pod_due_dos, 0) AS BIGINT) AS pod_due_dos,
  CAST(COALESCE(p.pod_complete_dos, 0) AS BIGINT) AS pod_complete_dos,
  CAST(COALESCE(p.aged_open_dos, 0) AS BIGINT) AS aged_open_dos,
  CAST(COALESCE(p.outstanding_qty, 0) AS BIGINT) AS outstanding_qty,
  sp.order_date = b.latest_date AS is_latest,
  date_trunc('MONTH', sp.order_date) = date_trunc('MONTH', b.latest_date) AS is_current_month
FROM spine AS sp
CROSS JOIN bounds AS b
LEFT JOIN per_day AS p
  ON p.dc_id = sp.dc_id AND p.store_id = sp.store_id
 AND p.transporter_id = sp.transporter_id AND p.order_date = sp.order_date
LEFT JOIN ${catalog}.${gold_schema}.dim_store AS s ON s.store_id = sp.store_id AND s.is_current
