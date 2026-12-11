-- Data coverage rows of the Store Operations dashboard's About page (sort_order 5 and up;
-- rows 1-4 come from data_status). Published to the semantic schema next to the
-- metric views, so dashboard viewers need no access to gold.
SELECT 5 AS sort_order, 'Data from' AS item, CAST(MIN(work_date) AS STRING) AS detail
FROM ${catalog}.${gold_schema}.fct_store_ops_labour_location_day
UNION ALL
SELECT 6, 'Data through', CAST(MAX(work_date) AS STRING)
FROM ${catalog}.${gold_schema}.fct_store_ops_labour_location_day
UNION ALL
SELECT 7, 'Stores', concat(CAST(COUNT(DISTINCT store_id) AS STRING), ' stores with staff')
FROM ${catalog}.${gold_schema}.fct_store_ops_labour_location_day
UNION ALL
SELECT 8, 'Shifts in the data',
       concat(CAST(SUM(scheduled_shifts) AS STRING), ' shifts, ',
              CAST(SUM(absent_shifts) + SUM(sick_shifts) AS STRING), ' missed')
FROM ${catalog}.${gold_schema}.fct_store_ops_shift_day
UNION ALL
SELECT 9, 'Refresh schedule', 'Daily at 06:20 UTC (job store_ops_daily), after core and sales; finance reads its labour cost'
UNION ALL
SELECT 10, 'Source', 'store_ops_*_metrics (metric views, semantic schema)'
