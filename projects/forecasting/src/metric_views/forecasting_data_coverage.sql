-- Data coverage rows of the Demand Forecast dashboard's About page (sort_order 5 and up;
-- rows 1-4 come from data_status). Published to the semantic schema next to the
-- metric views, so dashboard viewers need no access to gold.
SELECT 5 AS sort_order, 'History from' AS item, CAST(MIN(week_start) AS STRING) AS detail
FROM ${catalog}.${silver_schema}.forecasting_series_week
UNION ALL
SELECT 6, 'Last closed week', CAST(MAX(week_start) AS STRING)
FROM ${catalog}.${silver_schema}.forecasting_series_week
UNION ALL
SELECT 7, 'Latest forecast',
       concat('Made after week ', CAST(MAX(as_of_week) AS STRING), ', ',
              CAST(MAX(horizon_weeks) AS STRING), ' weeks ahead, ',
              CAST(COUNT(DISTINCT store_id) AS STRING), ' stores')
FROM ${catalog}.${gold_schema}.fct_forecasting_week
WHERE is_latest_run
UNION ALL
SELECT 8, 'Forecast method',
       COALESCE(MAX(CASE WHEN forecast_method = 'model'
                         THEN concat('Model version ', model_version, ' (champion)')
                         ELSE 'Seasonal naive (no champion model available)' END), 'No forecast yet')
FROM ${catalog}.${gold_schema}.fct_forecasting_week
WHERE is_latest_run
UNION ALL
SELECT 9, 'Refresh schedule', 'Weekly, Mondays 08:00 UTC (job forecasting_weekly), after sales'
UNION ALL
SELECT 10, 'Source', 'forecast_*_metrics (metric views, semantic schema)'
