-- Data coverage rows of the inventory dashboard's About page (sort_order 5 and up;
-- rows 1-4 come from data_status). Published to the semantic schema next to the
-- metric views, so dashboard viewers need no access to gold.
SELECT 5 AS sort_order, 'Data from' AS item, CAST(MIN(business_date) AS STRING) AS detail
FROM ${catalog}.${gold_schema}.fct_inventory_stock_day
UNION ALL
SELECT 6, 'Data through', CAST(MAX(business_date) AS STRING)
FROM ${catalog}.${gold_schema}.fct_inventory_stock_day
UNION ALL
SELECT 7, 'Stores and products',
       concat(CAST(COUNT(DISTINCT store_id) AS STRING), ' stores, ',
              CAST(COUNT(DISTINCT product_id) AS STRING), ' products')
FROM ${catalog}.${gold_schema}.fct_inventory_stock_day
UNION ALL
SELECT 8, 'Refresh schedule', 'Daily at 06:30 UTC (job inventory_daily), after sales_daily'
UNION ALL
SELECT 9, 'Source', 'inventory_metrics (metric view, semantic schema)'
