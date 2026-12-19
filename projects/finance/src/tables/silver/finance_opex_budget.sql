-- Operating expense budget per store, month and category (insert-only source).
SELECT
  store_id,
  CAST(budget_month AS DATE) AS budget_month,
  category,
  CAST(budget_amount AS DECIMAL(14, 2)) AS budget_amount
FROM ${catalog}.${bronze_schema}.finance_opex_budget
