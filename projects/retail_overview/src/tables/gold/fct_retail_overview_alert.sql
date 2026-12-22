-- Business alerts (phase 10): one row per store, date and rule that breached its threshold, rebuilt on
-- every run for the last 90 days of data. The rules, thresholds and severities are NOT here: they are the
-- alert_rule columns of gold.retail_overview_kpi_target (src/targets/kpi_targets.yml, data-derived proposals). This
-- query only measures the five signals and compares them with the rule:
--   SALES_DROP_VS_LY  net sales of the last 7 days over the same days last year (holiday-aligned) - 1,
--                     per store and day (fct_sales_calendar_day); needs 7 days and a full last year
--   AVAILABILITY_DROP in-stock share of store-product days, per store and day (fct_inventory_loss_day)
--   UNUSUAL_VOIDS     voids per receipt, per store and day, from 20 receipts (fct_sales_void_day)
--   CASH_SHORT        share of cash counts that came out short, per store and month, from 10 counts
--                     (fct_store_ops_cash_cashier_month); dated the month's last day with data. The
--                     amount itself is confidential, so the alert reports the share of counts
--   QUALITY_FAILURE   the score of a single store audit (fct_store_ops_audit_month)
-- direction = up means higher is better, so a value BELOW the threshold breaches; down is the reverse.
-- Severity is CRITICAL beyond alert_critical, else WARNING beyond alert_warning; `threshold` is the one that
-- was crossed. period_type says whether the date is a day or the end of a month (cash). Region is kept
-- for the ABAC row filter; there is no money on this table.
WITH bounds AS (
  SELECT MAX(business_date) AS last_date FROM ${catalog}.${gold_schema}.fct_sales_store_day
),
sales_roll AS (
  SELECT
    store_id,
    business_date,
    SUM(net_sales) OVER w AS sales_7d,
    SUM(net_sales_py_aligned) OVER w AS sales_7d_py,
    COUNT(1) OVER w AS days_7d,
    COUNT(net_sales_py_aligned) OVER w AS days_with_py_7d
  FROM ${catalog}.${gold_schema}.fct_sales_calendar_day
  WINDOW w AS (PARTITION BY store_id ORDER BY business_date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)
),
signals AS (
  SELECT
    'SALES_DROP_VS_LY' AS rule_id,
    store_id,
    business_date AS alert_date,
    'DAY' AS period_type,
    CAST(sales_7d / sales_7d_py - 1 AS DOUBLE) AS value
  FROM sales_roll
  WHERE days_7d = 7 AND days_with_py_7d = 7 AND sales_7d_py > 0
  UNION ALL
  SELECT
    'AVAILABILITY_DROP',
    store_id,
    business_date,
    'DAY',
    CAST(SUM(CASE WHEN is_in_stock THEN 1 ELSE 0 END) AS DOUBLE) / COUNT(1)
  FROM ${catalog}.${gold_schema}.fct_inventory_loss_day
  GROUP BY store_id, business_date
  UNION ALL
  SELECT
    'UNUSUAL_VOIDS',
    store_id,
    business_date,
    'DAY',
    CAST(voids AS DOUBLE) / receipts
  FROM ${catalog}.${gold_schema}.fct_sales_void_day
  WHERE receipts >= 20
  UNION ALL
  SELECT
    'CASH_SHORT',
    c.store_id,
    LEAST(last_day(c.month), b.last_date),
    'MONTH',
    CAST(SUM(c.short_counts) AS DOUBLE) / SUM(c.counts_done)
  FROM ${catalog}.${gold_schema}.fct_store_ops_cash_cashier_month AS c
  CROSS JOIN bounds AS b
  GROUP BY c.store_id, c.month, b.last_date
  HAVING SUM(c.counts_done) >= 10
  UNION ALL
  SELECT
    'QUALITY_FAILURE',
    store_id,
    audit_date,
    'DAY',
    CAST(score_points AS DOUBLE)
  FROM ${catalog}.${gold_schema}.fct_store_ops_audit_month
),
-- the rule row of the latest period that covers the signal's date
evaluated AS (
  SELECT
    s.rule_id,
    s.store_id,
    s.alert_date,
    s.period_type,
    s.value,
    t.kpi_name,
    t.kpi_label,
    t.direction,
    t.alert_warning,
    t.alert_critical
  FROM signals AS s
  CROSS JOIN bounds AS b
  JOIN ${catalog}.${gold_schema}.retail_overview_kpi_target AS t
    ON t.scope = 'store' AND t.alert_rule = s.rule_id AND s.alert_date BETWEEN t.period_start AND t.period_end
  WHERE s.alert_date > date_sub(b.last_date, 90) AND s.alert_date <= b.last_date
  QUALIFY ROW_NUMBER() OVER (PARTITION BY s.rule_id, s.store_id, s.alert_date ORDER BY t.period_start DESC) = 1
),
breached AS (
  SELECT
    *,
    CASE WHEN direction = 'up' THEN value < alert_critical ELSE value > alert_critical END AS is_critical,
    CASE WHEN direction = 'up' THEN value < alert_warning ELSE value > alert_warning END AS is_warning
  FROM evaluated
)
SELECT
  a.alert_date,
  CAST(date_trunc('MONTH', a.alert_date) AS DATE) AS month,
  a.period_type,
  a.store_id,
  st.region,
  a.rule_id,
  a.kpi_name,
  a.kpi_label AS rule_label,
  a.value,
  CASE WHEN a.is_critical THEN a.alert_critical ELSE a.alert_warning END AS threshold,
  CASE WHEN a.is_critical THEN 'CRITICAL' ELSE 'WARNING' END AS severity,
  a.direction,
  a.alert_date > date_sub(b.last_date, 7) AS is_recent
FROM breached AS a
CROSS JOIN bounds AS b
JOIN ${catalog}.${gold_schema}.dim_store AS st ON st.store_id = a.store_id AND st.is_current
WHERE a.is_warning OR a.is_critical
