-- Store P&L per month. Revenue and COGS come from the sales fact gold.fct_sales_store_month
-- (one definition of net sales); expenses and budget from the back office. Keys, measures
-- and region only (region for the ABAC row filter); store name and city come from core's
-- gold.dim_store through the metric-view join. Months are the
-- store's trading months; the current month is month-to-date (expenses accrue too).
--   gross_margin     = net_sales - cogs
--   opex             = rent + staff_cost + utilities + marketing
--   operating_profit = gross_margin - opex
-- *_py: last year. Net sales and COGS are the sales project's like-for-like values (the
-- same calendar days one year earlier); expenses are last year's booked month.
WITH expenses AS (
  SELECT
    store_id,
    expense_month AS month,
    SUM(CASE WHEN category = 'RENT' THEN amount ELSE 0 END) AS rent,
    SUM(CASE WHEN category = 'STAFF' THEN amount ELSE 0 END) AS staff_cost,
    SUM(CASE WHEN category = 'UTILITIES' THEN amount ELSE 0 END) AS utilities,
    SUM(CASE WHEN category = 'MARKETING' THEN amount ELSE 0 END) AS marketing
  FROM ${catalog}.${silver_schema}.finance_store_expenses
  GROUP BY store_id, expense_month
)
SELECT
  s.month,
  s.store_id,
  s.region,
  s.selling_area_m2,
  s.trading_days,
  s.last_business_date,
  CAST(s.net_sales AS DECIMAL(16, 2)) AS net_sales,
  CAST(b.budget_net_sales AS DECIMAL(16, 2)) AS budget_net_sales,
  CAST(s.cogs AS DECIMAL(16, 2)) AS cogs,
  CAST(s.net_sales - s.cogs AS DECIMAL(16, 2)) AS gross_margin,
  CAST(COALESCE(e.rent, 0) AS DECIMAL(16, 2)) AS rent,
  CAST(COALESCE(e.staff_cost, 0) AS DECIMAL(16, 2)) AS staff_cost,
  CAST(COALESCE(e.utilities, 0) AS DECIMAL(16, 2)) AS utilities,
  CAST(COALESCE(e.marketing, 0) AS DECIMAL(16, 2)) AS marketing,
  CAST(COALESCE(e.rent + e.staff_cost + e.utilities + e.marketing, 0) AS DECIMAL(16, 2)) AS opex,
  CAST(
    s.net_sales - s.cogs - COALESCE(e.rent + e.staff_cost + e.utilities + e.marketing, 0)
    AS DECIMAL(16, 2)
  ) AS operating_profit,
  CAST(s.net_sales_py AS DECIMAL(16, 2)) AS net_sales_py,
  CAST(s.cogs_py AS DECIMAL(16, 2)) AS cogs_py,
  CAST(s.net_sales_py - s.cogs_py AS DECIMAL(16, 2)) AS gross_margin_py,
  CAST(ly.rent AS DECIMAL(16, 2)) AS rent_py,
  CAST(ly.staff_cost AS DECIMAL(16, 2)) AS staff_cost_py,
  CAST(ly.utilities AS DECIMAL(16, 2)) AS utilities_py,
  CAST(ly.marketing AS DECIMAL(16, 2)) AS marketing_py,
  CAST(ly.rent + ly.staff_cost + ly.utilities + ly.marketing AS DECIMAL(16, 2)) AS opex_py,
  CAST(
    s.net_sales_py - s.cogs_py - (ly.rent + ly.staff_cost + ly.utilities + ly.marketing)
    AS DECIMAL(16, 2)
  ) AS operating_profit_py,
  s.month = MAX(s.month) OVER () AS is_current_month
FROM ${catalog}.${gold_schema}.fct_sales_store_month AS s
LEFT JOIN expenses AS e ON e.store_id = s.store_id AND e.month = s.month
LEFT JOIN expenses AS ly ON ly.store_id = s.store_id AND ly.month = add_months(s.month, -12)
LEFT JOIN ${catalog}.${silver_schema}.finance_sales_budget AS b
  ON b.store_id = s.store_id AND b.budget_month = s.month
