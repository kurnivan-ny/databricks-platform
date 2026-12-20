-- Rolling sales forecast against budget per store and month (phase 13.8).
-- Method (documented placeholder): the 3-month run rate. The forecast for a month is the average
-- net sales of the 3 closed months before it; months after the next one (L+2, L+3, with L = the
-- latest closed month) reuse the last 3 closed months, so the forecast is flat. A store needs 3
-- closed months of history, otherwise it has no forecast. The forecasting project's weekly
-- forecast (units, per category) is not used: it runs on its own schedule and has no monthly
-- store money total to read here.
--   net_sales_actual   net sales of CLOSED months only (the running month is month to date)
--   forecast_net_sales run-rate forecast (history months: the forecast made at the month start,
--                      which makes the accuracy measurable; open months: the live forecast)
--   budget_net_sales   the sales budget (NULL where there is none, e.g. months after the budget ends)
--   abs_forecast_error |actual - forecast| for closed months with a forecast
-- Rows: every store-month of the store P&L plus the two months after the running month.
-- Company-level numbers are sums of stores, so row scope (region) applies like the store P&L.
WITH latest AS (
  SELECT MAX(month) AS closed_month
  FROM ${catalog}.${gold_schema}.fct_finance_store_month
  WHERE NOT is_current_month
),
store_region AS (
  SELECT store_id, MAX_BY(region, month) AS region, MAX(month) AS last_month
  FROM ${catalog}.${gold_schema}.fct_finance_store_month
  GROUP BY store_id
),
closed AS (
  SELECT p.store_id, p.month, p.net_sales
  FROM ${catalog}.${gold_schema}.fct_finance_store_month AS p
  WHERE NOT p.is_current_month
),
spine AS (
  SELECT store_id, month FROM ${catalog}.${gold_schema}.fct_finance_store_month
  UNION
  SELECT r.store_id, add_months(l.closed_month, n.k)
  FROM store_region AS r
  CROSS JOIN latest AS l
  CROSS JOIN (SELECT EXPLODE(ARRAY(2, 3)) AS k) AS n
  WHERE r.last_month > l.closed_month  -- stores still trading in the running month
),
anchored AS (
  SELECT s.store_id, s.month, LEAST(s.month, add_months(l.closed_month, 1)) AS anchor, l.closed_month
  FROM spine AS s
  CROSS JOIN latest AS l
),
runrate AS (
  SELECT
    a.store_id,
    a.month,
    COUNT(1) AS months_used,
    AVG(c.net_sales) AS forecast_net_sales
  FROM anchored AS a
  JOIN closed AS c
    ON c.store_id = a.store_id AND c.month < a.anchor AND c.month >= add_months(a.anchor, -3)
  GROUP BY a.store_id, a.month
)
SELECT
  a.store_id,
  a.month,
  r.region,
  CAST(CASE WHEN a.month <= a.closed_month THEN p.net_sales END AS DECIMAL(16, 2)) AS net_sales_actual,
  CAST(CASE WHEN f.months_used = 3 THEN f.forecast_net_sales END AS DECIMAL(16, 2)) AS forecast_net_sales,
  CAST(b.budget_net_sales AS DECIMAL(16, 2)) AS budget_net_sales,
  CAST(CASE WHEN a.month <= a.closed_month AND f.months_used = 3
            THEN ABS(p.net_sales - f.forecast_net_sales) END AS DECIMAL(16, 2)) AS abs_forecast_error,
  a.month > a.closed_month AS is_open_month
FROM anchored AS a
JOIN store_region AS r ON r.store_id = a.store_id
LEFT JOIN ${catalog}.${gold_schema}.fct_finance_store_month AS p ON p.store_id = a.store_id AND p.month = a.month
LEFT JOIN runrate AS f ON f.store_id = a.store_id AND f.month = a.month
LEFT JOIN ${catalog}.${silver_schema}.finance_sales_budget AS b
  ON b.store_id = a.store_id AND b.budget_month = a.month
