-- Net-sales budget per store and month.
SELECT
  store_id,
  CAST(budget_month AS DATE) AS budget_month,
  CAST(budget_net_sales AS DECIMAL(16, 2)) AS budget_net_sales,
  updated_at
FROM ${catalog}.${bronze_schema}.finance_sales_budget
