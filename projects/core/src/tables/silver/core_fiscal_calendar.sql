-- One row per date: fiscal week (Monday-Sunday), 4-5-4 period and the comparable date last year.
SELECT
  CAST(date AS DATE) AS date,
  fiscal_year,
  fiscal_quarter,
  fiscal_month,
  fiscal_week,
  CAST(fiscal_week_start AS DATE) AS fiscal_week_start,
  CAST(fiscal_week_end AS DATE) AS fiscal_week_end,
  days_in_fiscal_week,
  fiscal_year_weeks,
  is_53_week_year,
  period_454,
  quarter_454,
  CAST(period_454_start AS DATE) AS period_454_start,
  CAST(period_454_end AS DATE) AS period_454_end,
  week_of_period_454,
  CAST(comparable_date_ly AS DATE) AS comparable_date_ly,
  fiscal_week_year
FROM ${catalog}.${bronze_schema}.core_mdm_fiscal_calendar
