-- Straight-line depreciation per capex item and month; net_book_value is what is left after the charge.
SELECT
  capex_id,
  CAST(depreciation_month AS DATE) AS depreciation_month,
  store_id,
  CAST(amount AS DECIMAL(14, 2)) AS amount,
  CAST(net_book_value AS DECIMAL(16, 2)) AS net_book_value
FROM ${catalog}.${bronze_schema}.finance_depreciation
