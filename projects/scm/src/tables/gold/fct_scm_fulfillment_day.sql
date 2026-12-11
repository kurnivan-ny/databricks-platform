-- Online orders per fulfilling location (a DC or a store), fulfilment type and order day.
-- One row for every combination that has orders, on EVERY day from the first to the latest
-- order day (days without orders are zeros), so each day has a last-year row.
-- The source has no order time: the promise is 24 hours after the order, so
-- order time = promised_at - 24 hours.
-- fulfillment_type: CLICK_COLLECT (status READY / COLLECTED), DELIVERY (PICKED / SHIPPED /
-- DELIVERED) or PENDING (PLACED: not picked yet, type not known).
-- Dispatch / ready time = shipped_at for a delivery, picked_at (ready for pickup) for click
-- and collect. promise met = delivered or collected no later than promised_at, counted on
-- completed orders only.
-- region = the region of the fulfilling store; DC-fulfilled orders have no region (a DC serves
-- several), so a region-restricted user does not see them (ABAC row filter).
WITH bounds AS (
  SELECT
    MIN(CAST(promised_at - INTERVAL 24 HOURS AS DATE)) AS first_date,
    MAX(CAST(promised_at - INTERVAL 24 HOURS AS DATE)) AS latest_date
  FROM ${catalog}.${silver_schema}.scm_fulfillment_orders
),
orders AS (
  SELECT
    f.fulfilled_from,
    CASE
      WHEN f.status IN ('READY', 'COLLECTED') THEN 'CLICK_COLLECT'
      WHEN f.status IN ('PICKED', 'SHIPPED', 'DELIVERED') THEN 'DELIVERY'
      ELSE 'PENDING'
    END AS fulfillment_type,
    CAST(f.promised_at - INTERVAL 24 HOURS AS DATE) AS order_date,
    f.promised_at - INTERVAL 24 HOURS AS placed_at,
    f.promised_at,
    f.picked_at,
    f.delivered_at,
    CASE
      WHEN f.status IN ('READY', 'COLLECTED') THEN f.picked_at
      ELSE f.shipped_at
    END AS dispatch_ready_at
  FROM ${catalog}.${silver_schema}.scm_fulfillment_orders AS f
),
per_day AS (
  SELECT
    fulfilled_from,
    fulfillment_type,
    order_date,
    COUNT(1) AS online_orders,
    SUM(CASE WHEN dispatch_ready_at IS NOT NULL THEN 1 ELSE 0 END) AS dispatched_orders,
    SUM(CASE WHEN dispatch_ready_at IS NOT NULL
             THEN timestampdiff(SECOND, placed_at, dispatch_ready_at) / 3600.0 ELSE 0 END) AS fulfil_hours_sum,
    SUM(CASE WHEN dispatch_ready_at IS NOT NULL
              AND timestampdiff(SECOND, placed_at, dispatch_ready_at) / 3600.0 <= 24 THEN 1 ELSE 0 END) AS dispatched_in_24h_orders,
    SUM(CASE WHEN delivered_at IS NOT NULL THEN 1 ELSE 0 END) AS completed_orders,
    SUM(CASE WHEN delivered_at IS NOT NULL AND delivered_at <= promised_at THEN 1 ELSE 0 END) AS promise_met_orders,
    SUM(CASE WHEN fulfillment_type = 'CLICK_COLLECT' AND delivered_at IS NOT NULL THEN 1 ELSE 0 END) AS collected_orders,
    SUM(CASE WHEN fulfillment_type = 'CLICK_COLLECT' AND delivered_at IS NOT NULL
             THEN timestampdiff(SECOND, picked_at, delivered_at) / 3600.0 ELSE 0 END) AS pickup_hours_sum
  FROM orders
  GROUP BY fulfilled_from, fulfillment_type, order_date
),
spine AS (
  SELECT k.fulfilled_from, k.fulfillment_type, d.order_date
  FROM (SELECT DISTINCT fulfilled_from, fulfillment_type FROM orders) AS k
  CROSS JOIN bounds AS b
  LATERAL VIEW explode(sequence(b.first_date, b.latest_date, INTERVAL 1 DAY)) d AS order_date
)
SELECT
  sp.order_date,
  CAST(date_trunc('MONTH', sp.order_date) AS DATE) AS month,
  sp.fulfilled_from,
  CASE WHEN dc.dc_id IS NOT NULL THEN 'DC' ELSE 'STORE' END AS source_type,
  CASE WHEN dc.dc_id IS NULL THEN s.region END AS region,
  sp.fulfillment_type,
  CAST(COALESCE(p.online_orders, 0) AS BIGINT) AS online_orders,
  CAST(COALESCE(p.dispatched_orders, 0) AS BIGINT) AS dispatched_orders,
  CAST(COALESCE(p.fulfil_hours_sum, 0) AS DOUBLE) AS fulfil_hours_sum,
  CAST(COALESCE(p.dispatched_in_24h_orders, 0) AS BIGINT) AS dispatched_in_24h_orders,
  CAST(COALESCE(p.completed_orders, 0) AS BIGINT) AS completed_orders,
  CAST(COALESCE(p.promise_met_orders, 0) AS BIGINT) AS promise_met_orders,
  CAST(COALESCE(p.collected_orders, 0) AS BIGINT) AS collected_orders,
  CAST(COALESCE(p.pickup_hours_sum, 0) AS DOUBLE) AS pickup_hours_sum,
  sp.order_date = b.latest_date AS is_latest,
  date_trunc('MONTH', sp.order_date) = date_trunc('MONTH', b.latest_date) AS is_current_month
FROM spine AS sp
CROSS JOIN bounds AS b
LEFT JOIN per_day AS p
  ON p.fulfilled_from = sp.fulfilled_from AND p.fulfillment_type = sp.fulfillment_type
 AND p.order_date = sp.order_date
LEFT JOIN ${catalog}.${gold_schema}.dim_dc AS dc ON dc.dc_id = sp.fulfilled_from
LEFT JOIN ${catalog}.${gold_schema}.dim_store AS s ON s.store_id = sp.fulfilled_from AND s.is_current
