-- Supplier back margin outside the selling margin: one row per invoice in its latest state
-- (INVOICED, then SETTLED). amount = basis_amount x rate. Rafaksi is never in this table: it is
-- in the supplier claims.
SELECT
  income_id,
  supplier_id,
  income_type,
  CAST(period_start AS DATE) AS period_start,
  CAST(period_end AS DATE) AS period_end,
  CAST(basis_amount AS DECIMAL(14, 2)) AS basis_amount,
  CAST(rate AS DECIMAL(12, 4)) AS rate,
  CAST(amount AS DECIMAL(14, 2)) AS amount,
  CAST(invoiced_date AS DATE) AS invoiced_date,
  status,
  CAST(settled_date AS DATE) AS settled_date,
  settlement_method,
  updated_at
FROM ${catalog}.${bronze_schema}.merchandising_supplier_income
