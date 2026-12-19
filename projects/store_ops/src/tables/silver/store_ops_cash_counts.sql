-- One row per store, cashier and day: the end-of-day cash count. expected_cash = opening_float +
-- cash_sales - cash_refunds; difference = counted_cash - expected_cash (negative = short).
-- Money is DECIMAL(12, 2) in the source and stays exact here.
SELECT
  store_id,
  CAST(business_date AS DATE) AS business_date,
  cashier_id,
  supervisor_id,
  CAST(opening_float AS DECIMAL(12, 2)) AS opening_float,
  CAST(cash_sales AS DECIMAL(12, 2)) AS cash_sales,
  CAST(cash_refunds AS DECIMAL(12, 2)) AS cash_refunds,
  CAST(expected_cash AS DECIMAL(12, 2)) AS expected_cash,
  CAST(counted_cash AS DECIMAL(12, 2)) AS counted_cash,
  CAST(difference AS DECIMAL(12, 2)) AS difference,
  CAST(counted_at AS TIMESTAMP) AS counted_at
FROM ${catalog}.${bronze_schema}.store_ops_cash_counts
