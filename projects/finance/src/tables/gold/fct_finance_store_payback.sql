-- Payback of the store capex, one row per store with capex, as of the latest CLOSED month (phase 13.8).
--   capex_total   = every capex item up to the end of that month (opening fit-out and refurbishments)
--   ebitda_ttm    = sum of the store's EBITDA (operating_profit_after_losses, before depreciation)
--                   over the 12 months up to and including that month; months_in_ttm counts the
--                   months the store traded in that window
--   payback_years = capex_total / ebitda_ttm, only when the store has the full 12 months and a
--                   positive EBITDA; otherwise NULL and payback_status says why. Under 12 months of
--                   history the figure is a PLACEHOLDER (not computed): a short window would
--                   annualise a seasonal or ramp-up period.
-- Keys, measures and region only (region: ABAC row filter). Money columns are confidential.
WITH latest AS (
  SELECT MAX(month) AS as_of_month
  FROM ${catalog}.${gold_schema}.fct_finance_store_month
  WHERE NOT is_current_month
),
ttm AS (
  SELECT
    p.store_id,
    MAX(p.region) AS region,
    COUNT(1) AS months_in_ttm,
    SUM(p.operating_profit_after_losses) AS ebitda_ttm
  FROM ${catalog}.${gold_schema}.fct_finance_store_month AS p
  CROSS JOIN latest AS l
  WHERE p.month <= l.as_of_month AND p.month > add_months(l.as_of_month, -12)
  GROUP BY p.store_id
),
capex AS (
  SELECT c.store_id, SUM(c.amount) AS capex_total
  FROM ${catalog}.${silver_schema}.finance_store_capex AS c
  CROSS JOIN latest AS l
  WHERE c.capex_date <= last_day(l.as_of_month)
  GROUP BY c.store_id
)
SELECT
  t.store_id,
  t.region,
  l.as_of_month,
  CAST(c.capex_total AS DECIMAL(16, 2)) AS capex_total,
  CAST(t.ebitda_ttm AS DECIMAL(16, 2)) AS ebitda_ttm,
  CAST(t.months_in_ttm AS INT) AS months_in_ttm,
  t.months_in_ttm = 12 AND t.ebitda_ttm > 0 AS is_payback_valid,
  CAST(CASE WHEN t.months_in_ttm = 12 AND t.ebitda_ttm > 0 THEN c.capex_total / t.ebitda_ttm END AS DOUBLE)
    AS payback_years,
  CASE
    WHEN t.months_in_ttm < 12 THEN 'PLACEHOLDER: under 12 months of history'
    WHEN t.ebitda_ttm <= 0 THEN 'NO PAYBACK: EBITDA is zero or negative'
    ELSE 'OK'
  END AS payback_status
FROM ttm AS t
JOIN capex AS c ON c.store_id = t.store_id
CROSS JOIN latest AS l
