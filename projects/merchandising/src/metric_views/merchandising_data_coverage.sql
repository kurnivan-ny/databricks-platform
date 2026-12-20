-- Data coverage rows of the merchandising dashboard's About page (sort_order 5 and up;
-- rows 1-4 come from data_status). Published to the semantic schema next to the
-- metric views, so dashboard viewers need no access to gold.
SELECT 5 AS sort_order, 'Data from' AS item, CAST(MIN(business_date) AS STRING) AS detail
FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
UNION ALL
SELECT 6, 'Data through', CAST(MAX(business_date) AS STRING)
FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
UNION ALL
SELECT 7, 'Promotions',
       concat(CAST(COUNT(DISTINCT promo_id) AS STRING), ' promotions, ',
              CAST(COUNT(1) AS STRING), ' store-product-days')
FROM ${catalog}.${gold_schema}.fct_merchandising_promo_product_day
UNION ALL
SELECT 8, 'Stores and products',
       concat(CAST(COUNT(DISTINCT store_id) AS STRING), ' stores, ',
              CAST(COUNT(DISTINCT product_id) AS STRING), ' products')
FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
UNION ALL
SELECT 9, 'Refresh schedule', 'Daily at 06:50 UTC (job merchandising_daily), after sales_daily, inventory_daily and scm_daily'
UNION ALL
SELECT 10, 'Source', 'merchandising_metrics, merchandising_promo_metrics, merchandising_range_metrics, merchandising_price_metrics, merchandising_rafaksi_metrics, merchandising_product_metrics, merchandising_category_metrics, merchandising_competitor_metrics, merchandising_vendor_metrics (metric views, semantic schema)'
UNION ALL
SELECT 11, 'Competitor checks and suppliers',
       concat(CAST(COUNT(1) AS STRING), ' price checks, ',
              CAST(COUNT(DISTINCT product_id) AS STRING), ' products')
FROM ${catalog}.${gold_schema}.fct_merchandising_competitor_week
