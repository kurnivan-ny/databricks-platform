-- Operating expenses per store, month and category as the back office books them.
SELECT
  store_id,
  CAST(expense_month AS DATE) AS expense_month,
  category,
  CAST(amount AS DECIMAL(14, 2)) AS amount,
  updated_at
FROM ${catalog}.${bronze_schema}.finance_store_expenses
