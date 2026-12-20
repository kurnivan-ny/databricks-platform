-- Cash control per store, cashier and month (phase 13.7): the end-of-day cash counts of
-- pos.cash_counts next to the same cashier's till exceptions (voids) from the sales project's
-- fct_sales_void_cashier_day. A cashier is a pseudonymous employee id (no name).
--   counts_done      cash counts (one per cashier and day on duty)
--   balanced_counts  counts with |difference| < 1 (a dollar of tolerance)
--   short_counts     counts short by 1 or more (difference <= -1);  over_counts  over by 1 or more
--   cash_expected    opening float + cash sales - cash refunds;  cash_counted  the counted cash
--   cash_difference  counted - expected (negative = short);  cash_abs_difference  sum of |difference|
--   cash_short_amount / cash_over_amount   the negative / positive differences summed separately
--   repeat_short_cashier  1 when the cashier was short on 3 or more days of the month (placeholder
--                         rule, catalog/kpis.yml repeat_short_cashiers); counted once per month
--   voids / void_amount   the cashier's voids and their value in the month (sales fact). A cashier
--                         with voids but no count (or the reverse) still has a row
-- Cash amounts are confidential (ABAC mask without cost access); counts and voids stay visible.
WITH count_agg AS (
  SELECT
    store_id,
    cashier_id,
    CAST(date_trunc('MONTH', business_date) AS DATE) AS month,
    COUNT(1) AS counts_done,
    SUM(CASE WHEN ABS(difference) < 1 THEN 1 ELSE 0 END) AS balanced_counts,
    SUM(CASE WHEN difference <= -1 THEN 1 ELSE 0 END) AS short_counts,
    SUM(CASE WHEN difference >= 1 THEN 1 ELSE 0 END) AS over_counts,
    SUM(expected_cash) AS cash_expected,
    SUM(counted_cash) AS cash_counted,
    SUM(difference) AS cash_difference,
    SUM(ABS(difference)) AS cash_abs_difference,
    SUM(CASE WHEN difference < 0 THEN difference ELSE 0 END) AS cash_short_amount,
    SUM(CASE WHEN difference > 0 THEN difference ELSE 0 END) AS cash_over_amount
  FROM ${catalog}.${silver_schema}.store_ops_cash_counts
  GROUP BY store_id, cashier_id, CAST(date_trunc('MONTH', business_date) AS DATE)
),
void_agg AS (
  SELECT store_id, cashier_id, month, SUM(voids) AS voids, SUM(void_amount) AS void_amount
  FROM (
    SELECT store_id, employee_id AS cashier_id, month, voids, void_amount
    FROM ${catalog}.${gold_schema}.fct_sales_void_cashier_day
  ) AS x
  GROUP BY store_id, cashier_id, month
),
latest AS (
  SELECT CAST(date_trunc('MONTH', MAX(business_date)) AS DATE) AS month
  FROM ${catalog}.${silver_schema}.store_ops_cash_counts
)
SELECT
  COALESCE(c.month, v.month) AS month,
  COALESCE(c.store_id, v.store_id) AS store_id,
  s.region,
  COALESCE(c.cashier_id, v.cashier_id) AS cashier_id,
  CAST(COALESCE(c.counts_done, 0) AS BIGINT) AS counts_done,
  CAST(COALESCE(c.balanced_counts, 0) AS BIGINT) AS balanced_counts,
  CAST(COALESCE(c.short_counts, 0) AS BIGINT) AS short_counts,
  CAST(COALESCE(c.over_counts, 0) AS BIGINT) AS over_counts,
  CAST(COALESCE(c.cash_expected, 0) AS DECIMAL(18, 2)) AS cash_expected,
  CAST(COALESCE(c.cash_counted, 0) AS DECIMAL(18, 2)) AS cash_counted,
  CAST(COALESCE(c.cash_difference, 0) AS DECIMAL(18, 2)) AS cash_difference,
  CAST(COALESCE(c.cash_abs_difference, 0) AS DECIMAL(18, 2)) AS cash_abs_difference,
  CAST(COALESCE(c.cash_short_amount, 0) AS DECIMAL(18, 2)) AS cash_short_amount,
  CAST(COALESCE(c.cash_over_amount, 0) AS DECIMAL(18, 2)) AS cash_over_amount,
  CAST(CASE WHEN COALESCE(c.short_counts, 0) >= 3 THEN 1 ELSE 0 END AS BIGINT) AS repeat_short_cashier,
  CAST(COALESCE(v.voids, 0) AS BIGINT) AS voids,
  CAST(COALESCE(v.void_amount, 0) AS DECIMAL(18, 2)) AS void_amount,
  COALESCE(c.month, v.month) = l.month AS is_current_month
FROM count_agg AS c
FULL OUTER JOIN void_agg AS v ON v.store_id = c.store_id AND v.cashier_id = c.cashier_id AND v.month = c.month
CROSS JOIN latest AS l
JOIN ${catalog}.${gold_schema}.dim_store AS s
  ON s.store_id = COALESCE(c.store_id, v.store_id) AND s.is_current
