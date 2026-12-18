-- Operating expense budget against actual per store, month and expense category (phase 13.8).
-- One row per store-month of the store P&L and category (RENT, STAFF, UTILITIES, MARKETING): the
-- actual comes from fct_finance_store_month (staff = the store_ops labour cost), the budget from
-- finance.opex_budget. budget_cost is NULL when the category has no budget for the month (the
-- budget starts with the second year, like the sales budget); the variance measures only compare
-- budgeted rows. Variance = actual - budget: positive = overspend.
-- Keys, measures and region only (region: ABAC row filter). Costs are confidential.
WITH actual AS (
  SELECT s.store_id, s.month, s.region, s.is_current_month, a.category, a.actual_cost
  FROM ${catalog}.${gold_schema}.fct_finance_store_month AS s
  LATERAL VIEW stack(
    4,
    'RENT', s.rent,
    'STAFF', s.staff_cost,
    'UTILITIES', s.utilities,
    'MARKETING', s.marketing
  ) a AS category, actual_cost
)
SELECT
  x.store_id,
  x.month,
  x.region,
  x.category,
  CAST(b.budget_amount AS DECIMAL(16, 2)) AS budget_cost,
  CAST(x.actual_cost AS DECIMAL(16, 2)) AS actual_cost,
  x.is_current_month
FROM actual AS x
LEFT JOIN ${catalog}.${silver_schema}.finance_opex_budget AS b
  ON b.store_id = x.store_id AND b.budget_month = x.month AND b.category = x.category
