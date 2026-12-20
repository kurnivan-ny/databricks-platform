-- Online fulfilment labour cost per DC and month, estimated for the online orders a DC ships.
-- The data has no cost per online order, so it is built from three sources:
--   online_orders        orders the DC fulfilled (scm.fulfillment_orders, fulfilled_from = a DC)
--   units per order      company-wide average of the DC-fulfilled online orders of the month: units sold /
--                        receipts of the virtual online store S900 (gold.fct_sales_store_day, channel ONLINE;
--                        online orders without a fulfilling store book to S900)
--   outbound cost / unit the DC's OUTBOUND labour cost / units processed of the month (scm.manpower_shifts;
--                        the units include these online orders, see simulator step 11)
-- est_online_units = online_orders x units per order; est_pick_pack_cost = est_online_units x outbound
-- cost per unit. Only picking and packing labour: no courier, packaging or last-mile cost (no source).
-- Cost columns are confidential (ABAC). No region (DC-level), no last year.
WITH orders AS (
  SELECT
    f.fulfilled_from AS dc_id,
    CAST(date_trunc('MONTH', f.promised_at - INTERVAL 24 HOURS) AS DATE) AS month,
    COUNT(1) AS online_orders
  FROM ${catalog}.${silver_schema}.scm_fulfillment_orders AS f
  JOIN ${catalog}.${gold_schema}.dim_dc AS dc ON dc.dc_id = f.fulfilled_from
  GROUP BY f.fulfilled_from, CAST(date_trunc('MONTH', f.promised_at - INTERVAL 24 HOURS) AS DATE)
),
online_basket AS (
  SELECT
    CAST(date_trunc('MONTH', business_date) AS DATE) AS month,
    SUM(units_sold) AS units_sold,
    SUM(transactions) AS receipts
  FROM ${catalog}.${gold_schema}.fct_sales_store_day
  WHERE channel = 'ONLINE' AND store_id IN (SELECT store_id FROM ${catalog}.${gold_schema}.dim_store WHERE is_virtual AND is_current)
  GROUP BY CAST(date_trunc('MONTH', business_date) AS DATE)
),
labour AS (
  SELECT
    dc_id,
    CAST(date_trunc('MONTH', work_date) AS DATE) AS month,
    SUM(cost) AS outbound_labour_cost,
    SUM(output_qty) AS outbound_units
  FROM ${catalog}.${silver_schema}.scm_manpower_shifts
  WHERE area = 'OUTBOUND'
  GROUP BY dc_id, CAST(date_trunc('MONTH', work_date) AS DATE)
),
bounds AS (
  SELECT MAX(month) AS latest_month FROM orders
)
SELECT
  o.month,
  o.dc_id,
  CAST(o.online_orders AS BIGINT) AS online_orders,
  CAST(o.online_orders * COALESCE(b.units_sold / NULLIF(b.receipts, 0), 0) AS DOUBLE) AS est_online_units,
  CAST(COALESCE(l.outbound_labour_cost, 0) AS DECIMAL(32, 2)) AS outbound_labour_cost,
  CAST(COALESCE(l.outbound_units, 0) AS BIGINT) AS outbound_units,
  CAST(o.online_orders * COALESCE(b.units_sold / NULLIF(b.receipts, 0), 0)
       * COALESCE(l.outbound_labour_cost / NULLIF(l.outbound_units, 0), 0) AS DECIMAL(32, 2)) AS est_pick_pack_cost,
  o.month = x.latest_month AS is_current_month
FROM orders AS o
CROSS JOIN bounds AS x
LEFT JOIN online_basket AS b ON b.month = o.month
LEFT JOIN labour AS l ON l.dc_id = o.dc_id AND l.month = o.month
