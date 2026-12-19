-- Store capital expenditure: one row per capex item (opening fit-out or refurbishment).
SELECT
  capex_id,
  store_id,
  CAST(capex_date AS DATE) AS capex_date,
  capex_type,
  asset_type,
  CAST(amount AS DECIMAL(16, 2)) AS amount,
  CAST(useful_life_months AS INT) AS useful_life_months
FROM ${catalog}.${bronze_schema}.finance_store_capex
