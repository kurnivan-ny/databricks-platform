-- Data coverage rows of the sales dashboard's About page (sort_order 5 and up;
-- rows 1-4 come from data_status). Published to the semantic schema next to the
-- metric views, so dashboard viewers need no access to gold.
SELECT 5 AS sort_order, 'Data from' AS item, CAST(MIN(business_date) AS STRING) AS detail
FROM ${catalog}.${gold_schema}.fct_sales_store_day
UNION ALL
SELECT 6, 'Data through', CAST(MAX(business_date) AS STRING)
FROM ${catalog}.${gold_schema}.fct_sales_store_day
UNION ALL
SELECT 7, 'Stores reporting on the latest day',
       concat(CAST(COUNT(DISTINCT CASE WHEN business_date = latest THEN store_id END) AS STRING),
              ' of ', CAST(COUNT(DISTINCT store_id) AS STRING))
FROM (SELECT store_id, business_date, MAX(business_date) OVER () AS latest
      FROM ${catalog}.${gold_schema}.fct_sales_store_day
      WHERE channel = 'STORE')
UNION ALL
SELECT 8, 'Refresh schedule', 'Daily at 06:00 UTC (job sales_daily)'
UNION ALL
SELECT 9, 'Source', 'sales_store_metrics and sales_category_metrics (metric views, semantic schema)'
