-- Data coverage rows of the finance dashboard's About page (sort_order 5 and up;
-- rows 1-4 come from data_status). Published to the semantic schema next to the
-- metric views, so dashboard viewers need no access to gold.
SELECT 5 AS sort_order, 'Months from' AS item, CAST(MIN(month) AS STRING) AS detail
FROM ${catalog}.${gold_schema}.fct_finance_store_month
UNION ALL
SELECT 6, 'Months through', concat(CAST(MAX(month) AS STRING), ' (month to date)')
FROM ${catalog}.${gold_schema}.fct_finance_store_month
UNION ALL
SELECT 7, 'Store-months with a budget',
       concat(CAST(COUNT(budget_net_sales) AS STRING), ' of ', CAST(COUNT(*) AS STRING))
FROM ${catalog}.${gold_schema}.fct_finance_store_month
UNION ALL
SELECT 8, 'Refresh schedule', 'Daily at 07:10 UTC (job finance_daily), after sales_daily, store_ops_daily, inventory_daily and merchandising_daily'
UNION ALL
SELECT 9, 'Source', 'finance_metrics and finance_company_metrics (metric views, semantic schema)'
