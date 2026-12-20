-- One row per active member and month from the month of the member's first purchase: the
-- monthly RFM snapshot, cohort age, re-activation, purchase intervals and omnichannel use.
-- Pseudonymous: customer_id, home store and region only (no name, e-mail or phone).
--   cohort_month      month of the first purchase (first SALE receipt); months_since_first = age
--   visits_12m / net_sales_12m   SALE receipts and net sales of the 12 months up to this month
--   recency_days      days from the last purchase to the end of the month (the last data day for
--                     the running month)
--   r/f/m_score       1-5 by position among all scored members of the month (CUME_DIST: equal
--                     values share a score); R: more recent = higher, F: visits_12m, M: net_sales_12m
--   rfm_segment       New          first purchase in this month or the 2 months before
--                     Champions    R, F and M all 4-5            Loyal        R 3-5 and F 3-5
--                     At risk      R 1-2, F 3-5                  Hibernating  R 1-2, F 1-2
--                     Potential    R 3-5, F 1-2
--   is_buyer          bought (SALE receipt) in the month; retention = buyers / members of the cohort
--   is_lapsed_3m      no purchase in the 3 full months before this month (previous purchase 4 or
--                     more months back); is_reactivated = lapsed and bought this month
--   is_omnichannel    bought both in a store and online in the month
--   interval_days / interval_count   days between consecutive purchase days, booked to the month
--                     of the later one; average purchase interval = sum of days / count
--   gross_margin_12m  net_sales_12m x the region's gross margin % of the same 12 months
--                     (fct_sales_store_day: (net sales - cogs) / net sales). Confidential.
--   window_months     months in the 12-month window the member has (min(12, age + 1))
--   churn_base, churned   from fct_crm_customer_month (monthly churn, expected lifetime of the CLV)
-- *_py: the same member 12 months earlier (0 when the member had no row then); NULL = less than
-- a year of data. Month counts are the full month last year, so compare closed months.
WITH bounds AS (
  SELECT
    CAST(DATE_TRUNC('MONTH', MIN(business_date)) AS DATE) AS first_month,
    MAX(business_date) AS last_date
  FROM ${catalog}.${gold_schema}.fct_sales_store_day
),
gm_month AS (
  SELECT
    region,
    month,
    SUM(net_sales) AS net_sales,
    SUM(cogs) AS product_cogs
  FROM ${catalog}.${gold_schema}.fct_sales_store_day
  GROUP BY region, month
),
gm AS (
  SELECT
    region,
    month,
    1 - SUM(product_cogs) OVER w / NULLIF(SUM(net_sales) OVER w, 0) AS gm_ratio
  FROM gm_month
  WINDOW w AS (PARTITION BY region ORDER BY month ROWS BETWEEN 11 PRECEDING AND CURRENT ROW)
),
sales AS (
  SELECT customer_id, month, business_date, channel, visits, net_sales
  FROM ${catalog}.${gold_schema}.fct_sales_member_txn
),
buys AS (
  SELECT
    customer_id,
    month,
    SUM(visits) AS visits,
    SUM(net_sales) AS net_sales,
    SUM(CASE WHEN channel = 'STORE' THEN visits ELSE 0 END) AS store_visits,
    SUM(CASE WHEN channel = 'ONLINE' THEN visits ELSE 0 END) AS online_visits,
    MAX(CASE WHEN visits > 0 THEN business_date END) AS last_visit_date
  FROM sales
  GROUP BY customer_id, month
),
visit_days AS (
  SELECT
    customer_id,
    business_date,
    DATEDIFF(business_date, LAG(business_date) OVER (PARTITION BY customer_id ORDER BY business_date)) AS gap_days
  FROM (SELECT DISTINCT customer_id, business_date FROM sales WHERE visits > 0)
),
intervals AS (
  SELECT
    customer_id,
    CAST(DATE_TRUNC('MONTH', business_date) AS DATE) AS month,
    SUM(gap_days) AS interval_days,
    COUNT(gap_days) AS interval_count
  FROM visit_days
  GROUP BY customer_id, CAST(DATE_TRUNC('MONTH', business_date) AS DATE)
),
cohorts AS (
  SELECT customer_id, MIN(month) AS cohort_month
  FROM buys
  WHERE visits > 0
  GROUP BY customer_id
),
spine AS (
  SELECT
    c.customer_id,
    c.month,
    c.home_store_id,
    c.region,
    c.churn_base,
    c.churned,
    c.is_current_month,
    k.cohort_month,
    CAST(MONTHS_BETWEEN(c.month, k.cohort_month) AS INT) AS months_since_first
  FROM ${catalog}.${gold_schema}.fct_crm_customer_month AS c
  JOIN cohorts AS k ON k.customer_id = c.customer_id AND c.month >= k.cohort_month
  WHERE c.is_member = 1
),
base AS (
  SELECT
    s.*,
    COALESCE(b.visits, 0) AS visits,
    COALESCE(b.net_sales, 0) AS net_sales,
    COALESCE(b.store_visits, 0) AS store_visits,
    COALESCE(b.online_visits, 0) AS online_visits,
    b.last_visit_date,
    COALESCE(i.interval_days, 0) AS interval_days,
    COALESCE(i.interval_count, 0) AS interval_count,
    m.gm_ratio
  FROM spine AS s
  LEFT JOIN buys AS b ON b.customer_id = s.customer_id AND b.month = s.month
  LEFT JOIN intervals AS i ON i.customer_id = s.customer_id AND i.month = s.month
  LEFT JOIN gm AS m ON m.region <=> s.region AND m.month = s.month
),
rolled AS (
  SELECT
    *,
    SUM(visits) OVER (PARTITION BY customer_id ORDER BY month ROWS BETWEEN 11 PRECEDING AND CURRENT ROW) AS visits_12m,
    SUM(net_sales) OVER (PARTITION BY customer_id ORDER BY month ROWS BETWEEN 11 PRECEDING AND CURRENT ROW) AS net_sales_12m,
    MAX(last_visit_date) OVER (PARTITION BY customer_id ORDER BY month ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS last_purchase_date,
    MAX(CASE WHEN visits > 0 THEN month END) OVER (PARTITION BY customer_id ORDER BY month ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS prev_buy_month
  FROM base
),
recency AS (
  SELECT
    r.*,
    DATEDIFF(LEAST(LAST_DAY(r.month), b.last_date), r.last_purchase_date) AS recency_days
  FROM rolled AS r
  CROSS JOIN bounds AS b
),
scored AS (
  SELECT
    *,
    LEAST(5, CAST(CEIL(5 * CUME_DIST() OVER (PARTITION BY month ORDER BY recency_days DESC)) AS INT)) AS r_score,
    LEAST(5, CAST(CEIL(5 * CUME_DIST() OVER (PARTITION BY month ORDER BY visits_12m)) AS INT)) AS f_score,
    LEAST(5, CAST(CEIL(5 * CUME_DIST() OVER (PARTITION BY month ORDER BY net_sales_12m)) AS INT)) AS m_score
  FROM recency
),
flagged AS (
  SELECT
    *,
    CASE
      WHEN months_since_first <= 2 THEN 'New'
      WHEN r_score >= 4 AND f_score >= 4 AND m_score >= 4 THEN 'Champions'
      WHEN r_score >= 3 AND f_score >= 3 THEN 'Loyal'
      WHEN r_score <= 2 AND f_score >= 3 THEN 'At risk'
      WHEN r_score <= 2 THEN 'Hibernating'
      ELSE 'Potential'
    END AS rfm_segment,
    CAST(visits > 0 AS INT) AS is_buyer,
    CAST(visits_12m > 0 AS INT) AS is_active_12m,
    CAST(store_visits > 0 AND online_visits > 0 AS INT) AS is_omnichannel,
    CAST(prev_buy_month IS NOT NULL AND prev_buy_month <= ADD_MONTHS(month, -4) AS INT) AS is_lapsed_3m,
    LEAST(12, months_since_first + 1) AS window_months
  FROM scored
),
lagged AS (
  SELECT
    *,
    CAST(is_lapsed_3m = 1 AND is_buyer = 1 AS INT) AS is_reactivated,
    CAST(rfm_segment = 'Champions' AS INT) AS is_champion,
    LAG(is_buyer, 12) OVER w AS is_buyer_lag,
    LAG(is_omnichannel, 12) OVER w AS is_omnichannel_lag,
    LAG(is_lapsed_3m, 12) OVER w AS is_lapsed_lag,
    LAG(CAST(is_lapsed_3m = 1 AND is_buyer = 1 AS INT), 12) OVER w AS is_reactivated_lag,
    LAG(interval_days, 12) OVER w AS interval_days_lag,
    LAG(interval_count, 12) OVER w AS interval_count_lag,
    LAG(CAST(rfm_segment = 'Champions' AS INT), 12) OVER w AS is_champion_lag,
    LAG(1, 12) OVER w AS is_scored_lag
  FROM flagged
  WINDOW w AS (PARTITION BY customer_id ORDER BY month)
)
SELECT
  l.customer_id,
  l.month,
  l.home_store_id,
  l.region,
  l.cohort_month,
  l.months_since_first,
  l.window_months,
  l.visits,
  l.net_sales,
  l.store_visits,
  l.online_visits,
  l.visits_12m,
  l.net_sales_12m,
  CAST(l.net_sales_12m * l.gm_ratio AS DECIMAL(18, 6)) AS gross_margin_12m,
  l.recency_days,
  l.r_score,
  l.f_score,
  l.m_score,
  l.rfm_segment,
  1 AS is_scored,
  l.is_buyer,
  l.is_active_12m,
  l.is_omnichannel,
  l.is_lapsed_3m,
  l.is_reactivated,
  l.is_champion,
  l.interval_days,
  l.interval_count,
  l.churn_base,
  l.churned,
  l.is_current_month,
  CASE WHEN l.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(l.is_buyer_lag, 0) END AS is_buyer_py,
  CASE WHEN l.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(l.is_omnichannel_lag, 0) END AS is_omnichannel_py,
  CASE WHEN l.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(l.is_lapsed_lag, 0) END AS is_lapsed_3m_py,
  CASE WHEN l.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(l.is_reactivated_lag, 0) END AS is_reactivated_py,
  CASE WHEN l.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(l.interval_days_lag, 0) END AS interval_days_py,
  CASE WHEN l.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(l.interval_count_lag, 0) END AS interval_count_py,
  CASE WHEN l.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(l.is_champion_lag, 0) END AS is_champion_py,
  CASE WHEN l.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(l.is_scored_lag, 0) END AS is_scored_py
FROM lagged AS l
CROSS JOIN bounds AS b
