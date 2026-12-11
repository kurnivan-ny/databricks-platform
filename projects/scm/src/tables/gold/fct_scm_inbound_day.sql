-- Supplier purchase-order lines per DC, supplier, product and PO day (the day the PO was
-- created). One row for every combination that has PO lines, on EVERY day from the first to
-- the latest PO day (days without POs are zeros), so each day has a last-year row.
-- Keys and additive measures only: DC, supplier and product attributes come from core's
-- dim_dc / dim_supplier / dim_product through the metric-view joins. No region: a DC serves
-- several regions, so inbound is network-level data (no ABAC row scope).
-- A line is CLOSED once it is goods-received (gr_at). Ratios use closed lines as denominator:
--   on time  = goods receipt no later than the date the supplier promised (expected_at)
--   in full  = received quantity >= ordered quantity
--   lead time = release to the supplier -> goods receipt; dock to stock = arrival at the DC
--   (inbound step 5) -> goods receipt (step 8)
-- Open lines (not received yet) carry their age in days since release, counted to the latest
-- inbound event, so PO aging does not depend on the day the job runs.
WITH bounds AS (
  SELECT
    MIN(CAST(ordered_at AS DATE)) AS first_date,
    MAX(CAST(ordered_at AS DATE)) AS latest_date,
    (SELECT MAX(CAST(event_ts AS DATE)) FROM ${catalog}.${silver_schema}.scm_inbound_events) AS as_of
  FROM ${catalog}.${silver_schema}.scm_purchase_orders
),
arrivals AS (
  SELECT po_id, MIN(event_ts) AS arrival_at
  FROM ${catalog}.${silver_schema}.scm_inbound_events
  WHERE step = 5
  GROUP BY po_id
),
po_lines AS (
  SELECT
    p.dc_id,
    p.supplier_id,
    l.product_id,
    CAST(p.ordered_at AS DATE) AS po_date,
    l.po_qty,
    l.gr_at IS NOT NULL AS closed,
    COALESCE(l.received_qty, 0) AS received_qty,
    l.gr_at <= p.expected_at AS on_time,
    timestampdiff(SECOND, p.released_at, l.gr_at) / 3600.0 AS lead_hours,
    timestampdiff(SECOND, a.arrival_at, l.gr_at) / 3600.0 AS dock_hours,
    a.arrival_at IS NOT NULL AS has_arrival,
    datediff(b.as_of, CAST(COALESCE(p.released_at, p.ordered_at) AS DATE)) AS age_days
  FROM ${catalog}.${silver_schema}.scm_po_lines AS l
  JOIN ${catalog}.${silver_schema}.scm_purchase_orders AS p ON p.po_id = l.po_id
  LEFT JOIN arrivals AS a ON a.po_id = l.po_id
  CROSS JOIN bounds AS b
),
per_day AS (
  SELECT
    dc_id,
    supplier_id,
    product_id,
    po_date,
    COUNT(1) AS po_lines,
    SUM(po_qty) AS po_qty,
    SUM(CASE WHEN closed THEN 1 ELSE 0 END) AS closed_lines,
    SUM(CASE WHEN closed THEN po_qty ELSE 0 END) AS po_qty_closed,
    SUM(CASE WHEN closed THEN received_qty ELSE 0 END) AS received_qty,
    SUM(CASE WHEN closed AND on_time THEN 1 ELSE 0 END) AS on_time_lines,
    SUM(CASE WHEN closed AND received_qty >= po_qty THEN 1 ELSE 0 END) AS in_full_lines,
    SUM(CASE WHEN closed AND on_time AND received_qty >= po_qty THEN 1 ELSE 0 END) AS otif_lines,
    SUM(CASE WHEN closed THEN lead_hours ELSE 0 END) AS lead_hours_sum,
    SUM(CASE WHEN closed AND has_arrival THEN 1 ELSE 0 END) AS dock_lines,
    SUM(CASE WHEN closed AND has_arrival THEN dock_hours ELSE 0 END) AS dock_hours_sum,
    SUM(CASE WHEN closed THEN abs(received_qty - po_qty) ELSE 0 END) AS abs_diff_qty,
    SUM(CASE WHEN closed THEN greatest(po_qty - received_qty, 0) ELSE 0 END) AS shortage_qty,
    SUM(CASE WHEN closed THEN greatest(received_qty - po_qty, 0) ELSE 0 END) AS over_receipt_qty,
    SUM(CASE WHEN NOT closed THEN 1 ELSE 0 END) AS open_lines,
    SUM(CASE WHEN NOT closed THEN age_days ELSE 0 END) AS open_age_days_sum
  FROM po_lines
  GROUP BY dc_id, supplier_id, product_id, po_date
),
spine AS (
  SELECT k.dc_id, k.supplier_id, k.product_id, d.po_date
  FROM (SELECT DISTINCT dc_id, supplier_id, product_id FROM po_lines) AS k
  CROSS JOIN bounds AS b
  LATERAL VIEW explode(sequence(b.first_date, b.latest_date, INTERVAL 1 DAY)) d AS po_date
)
SELECT
  sp.po_date,
  CAST(date_trunc('MONTH', sp.po_date) AS DATE) AS month,
  sp.dc_id,
  sp.supplier_id,
  sp.product_id,
  CAST(COALESCE(p.po_lines, 0) AS BIGINT) AS po_lines,
  CAST(COALESCE(p.po_qty, 0) AS BIGINT) AS po_qty,
  CAST(COALESCE(p.closed_lines, 0) AS BIGINT) AS closed_lines,
  CAST(COALESCE(p.po_qty_closed, 0) AS BIGINT) AS po_qty_closed,
  CAST(COALESCE(p.received_qty, 0) AS BIGINT) AS received_qty,
  CAST(COALESCE(p.on_time_lines, 0) AS BIGINT) AS on_time_lines,
  CAST(COALESCE(p.in_full_lines, 0) AS BIGINT) AS in_full_lines,
  CAST(COALESCE(p.otif_lines, 0) AS BIGINT) AS otif_lines,
  CAST(COALESCE(p.lead_hours_sum, 0) AS DOUBLE) AS lead_hours_sum,
  CAST(COALESCE(p.dock_lines, 0) AS BIGINT) AS dock_lines,
  CAST(COALESCE(p.dock_hours_sum, 0) AS DOUBLE) AS dock_hours_sum,
  CAST(COALESCE(p.abs_diff_qty, 0) AS BIGINT) AS abs_diff_qty,
  CAST(COALESCE(p.shortage_qty, 0) AS BIGINT) AS shortage_qty,
  CAST(COALESCE(p.over_receipt_qty, 0) AS BIGINT) AS over_receipt_qty,
  CAST(COALESCE(p.open_lines, 0) AS BIGINT) AS open_lines,
  CAST(COALESCE(p.open_age_days_sum, 0) AS BIGINT) AS open_age_days_sum,
  sp.po_date = b.latest_date AS is_latest,
  date_trunc('MONTH', sp.po_date) = date_trunc('MONTH', b.latest_date) AS is_current_month
FROM spine AS sp
CROSS JOIN bounds AS b
LEFT JOIN per_day AS p
  ON p.dc_id = sp.dc_id AND p.supplier_id = sp.supplier_id
 AND p.product_id = sp.product_id AND p.po_date = sp.po_date
