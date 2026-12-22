-- Data coverage rows of the CRM dashboard's About page (sort_order 5 and up;
-- rows 1-4 come from data_status). Published to the semantic schema next to the
-- metric views, so dashboard viewers need no access to gold.
SELECT 5 AS sort_order, 'Members from' AS item, CAST(MIN(month) AS STRING) AS detail
FROM ${catalog}.${gold_schema}.fct_crm_customer_month
UNION ALL
SELECT 6, 'Months through', concat(CAST(MAX(month) AS STRING), ' (month to date)')
FROM ${catalog}.${gold_schema}.fct_crm_customer_month
UNION ALL
SELECT 7, 'Members at the latest month',
       CAST(SUM(is_member) AS STRING)
FROM ${catalog}.${gold_schema}.fct_crm_customer_month
WHERE is_current_month
UNION ALL
SELECT 8, 'Campaigns with a closed response window',
       concat(CAST(COUNT(DISTINCT CASE WHEN window_closed THEN campaign_id END) AS STRING),
              ' of ', CAST(COUNT(DISTINCT campaign_id) AS STRING))
FROM ${catalog}.${gold_schema}.fct_crm_campaign
UNION ALL
SELECT 9, 'Tickets opened through', CAST(MAX(month) AS STRING)
FROM ${catalog}.${gold_schema}.fct_crm_service_month
UNION ALL
SELECT 10, 'NPS answers through', CAST(MAX(month) AS STRING)
FROM ${catalog}.${gold_schema}.fct_crm_nps_month
UNION ALL
SELECT 11, 'Vouchers issued since', COALESCE(CAST(MIN(month) AS STRING), 'no vouchers yet')
FROM ${catalog}.${gold_schema}.fct_crm_voucher_month
UNION ALL
SELECT 12, 'Refresh schedule', 'Daily at 07:00 UTC (job crm_daily), after sales_daily'
UNION ALL
SELECT 13, 'Source', 'crm_member_metrics, crm_store_metrics, crm_campaign_metrics, crm_service_metrics, crm_nps_metrics, crm_rfm_metrics and crm_voucher_metrics (metric views, semantic schema)'
