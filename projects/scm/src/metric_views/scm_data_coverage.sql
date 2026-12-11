-- Data coverage rows of the SCM dashboard's About page (sort_order 5 and up;
-- rows 1-4 come from data_status). Published to the semantic schema next to the
-- metric views, so dashboard viewers need no access to gold.
SELECT 5 AS sort_order, 'Data from' AS item, CAST(MIN(order_date) AS STRING) AS detail
FROM ${catalog}.${gold_schema}.fct_scm_outbound_day
UNION ALL
SELECT 6, 'Data through', CAST(MAX(order_date) AS STRING)
FROM ${catalog}.${gold_schema}.fct_scm_outbound_day
UNION ALL
SELECT 7, 'Network',
       concat(CAST(COUNT(DISTINCT dc_id) AS STRING), ' DCs, ',
              CAST(COUNT(DISTINCT store_id) AS STRING), ' stores, ',
              CAST(COUNT(DISTINCT transporter_id) AS STRING), ' transporters')
FROM ${catalog}.${gold_schema}.fct_scm_outbound_day
UNION ALL
SELECT 8, 'Orders in the data',
       concat(CAST(SUM(do_count) AS STRING), ' delivery orders, ',
              CAST((SELECT SUM(po_lines) FROM ${catalog}.${gold_schema}.fct_scm_inbound_day) AS STRING),
              ' PO lines, ',
              CAST((SELECT SUM(online_orders) FROM ${catalog}.${gold_schema}.fct_scm_fulfillment_day) AS STRING),
              ' online orders')
FROM ${catalog}.${gold_schema}.fct_scm_outbound_day
UNION ALL
SELECT 9, 'Refresh schedule', 'Daily at 06:40 UTC (job scm_daily), after core and inventory'
UNION ALL
SELECT 10, 'Source', 'scm_*_metrics (metric views, semantic schema)'
