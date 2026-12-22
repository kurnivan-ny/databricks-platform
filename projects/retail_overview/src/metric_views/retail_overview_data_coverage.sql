-- Data coverage rows of the Retail Overview dashboard's About page (sort_order 5 and up;
-- rows 1-4 come from data_status). Published to the semantic schema next to the
-- metric views, so dashboard viewers need no access to gold.
SELECT 5 AS sort_order, 'Data through (month)' AS item, CAST(MAX(month) AS STRING) AS detail
FROM ${catalog}.${gold_schema}.fct_retail_overview_store_month
UNION ALL
SELECT 6, 'Stores scored', concat(CAST(COUNT(DISTINCT store_id) AS STRING), ' stores, ', CAST(COUNT(health_score) AS STRING), ' store-months with a score')
FROM ${catalog}.${gold_schema}.fct_retail_overview_store_month
UNION ALL
SELECT 7, 'Alerts', concat(CAST(COUNT(1) AS STRING), ' in the last 90 days of data, ', CAST(COALESCE(SUM(CASE WHEN is_recent THEN 1 ELSE 0 END), 0) AS STRING), ' in the last 7 days')
FROM ${catalog}.${gold_schema}.fct_retail_overview_alert
UNION ALL
SELECT 8, 'Targets', concat(CAST(COALESCE(SUM(CASE WHEN status = 'proposed' THEN 1 ELSE 0 END), 0) AS STRING), ' proposed, ', CAST(COALESCE(SUM(CASE WHEN status = 'placeholder' THEN 1 ELSE 0 END), 0) AS STRING), ' placeholder, ', CAST(COALESCE(SUM(CASE WHEN status = 'agreed' THEN 1 ELSE 0 END), 0) AS STRING), ' agreed (src/targets/kpi_targets.yml)')
FROM ${catalog}.${gold_schema}.retail_overview_kpi_target
UNION ALL
SELECT 9, 'Refresh schedule', 'Daily, started by the orchestrator job retail_daily after finance and forecasting (job retail_overview_daily); no schedule of its own'
UNION ALL
SELECT 10, 'Source', 'retail_overview_*_metrics (metric views, semantic schema)'
