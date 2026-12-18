-- Open-to-buy budget at cost per category and month (the plan; what was bought comes from the
-- purchase-order lines of the supply chain gold).
SELECT
  category,
  CAST(plan_month AS DATE) AS plan_month,
  CAST(otb_budget_cost AS DECIMAL(14, 2)) AS otb_budget_cost,
  updated_at
FROM ${catalog}.${bronze_schema}.merchandising_otb_plan
