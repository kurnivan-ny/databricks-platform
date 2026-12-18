-- One row per member and month, from the member's join month (or the first month of the
-- history) to the latest month: member base, member sales and loyalty points.
-- Pseudonymous: customer_id, home store and tier only. Attributes come from dim_customer /
-- dim_store through the metric-view joins; region is the home store's (ABAC row filter).
--   is_member      member at month end (joined, not erased)
--   is_new_member  joined in this month
--   active_12m     member who bought in the last 12 months (this month included); NULL
--                  until 12 months of history exist, so early months are not understated
--   is_repeat_12m  active member with 2 or more receipts in those 12 months
--   churn_base     active_12m of the previous month; churned = left that base this month
--                  (no purchase for 12 months, or erased). Monthly churn proxy.
--   tier           tier the member held this month: the loyalty rule applied to the net
--                  points earned in the 12 months before the month (SILVER >= 1250,
--                  GOLD >= 2900), so history is right even though the source keeps only
--                  the current tier (dim_customer.tier = tier today)
--   points_*       from the ledger; points_balance_end = running sum of all points
-- *_py: one year earlier. Flows (visits, net sales, points) use the same calendar days
-- (like-for-like, so the running month is compared with the same days last year); counts
-- and balances are the member's value 12 months earlier. NULL = less than a year of data
-- (active_12m_py and is_repeat_12m_py need 23 months: the 12-month window must be complete
-- last year too).
WITH bounds AS (
  SELECT
    CAST(DATE_TRUNC('MONTH', MIN(business_date)) AS DATE) AS first_month,
    CAST(DATE_TRUNC('MONTH', MAX(business_date)) AS DATE) AS last_month,
    MAX(business_date) AS last_date
  FROM ${catalog}.${gold_schema}.fct_sales_store_day
),
customers AS (
  SELECT
    customer_id,
    home_store_id,
    region,
    joined_month,
    CAST(DATE_TRUNC('MONTH', erased_date) AS DATE) AS erased_month
  FROM ${catalog}.${gold_schema}.dim_customer
  WHERE is_current
),
spine AS (
  SELECT c.*, m.month
  FROM customers AS c
  CROSS JOIN bounds AS b
  LATERAL VIEW explode(
    sequence(LEAST(GREATEST(c.joined_month, b.first_month), b.last_month), b.last_month, INTERVAL 1 MONTH)
  ) m AS month
  WHERE c.joined_month <= b.last_month
),
receipts AS (
  SELECT
    customer_id,
    month,
    SUM(visits) AS visits,
    SUM(net_sales) AS net_sales,
    SUM(units_sold) AS units_sold
  FROM ${catalog}.${gold_schema}.fct_sales_member_txn
  GROUP BY customer_id, month
),
points AS (
  SELECT
    customer_id,
    CAST(DATE_TRUNC('MONTH', business_date) AS DATE) AS month,
    SUM(CASE WHEN entry_type = 'EARN' THEN points ELSE 0 END) AS points_earned,
    SUM(CASE WHEN entry_type = 'REDEEM' THEN -points ELSE 0 END) AS points_redeemed,
    SUM(CASE WHEN entry_type = 'EXPIRE' THEN -points ELSE 0 END) AS points_expired,
    SUM(CASE WHEN entry_type = 'REVERSAL' THEN -points ELSE 0 END) AS points_reversed,
    SUM(points) AS points_net
  FROM ${catalog}.${silver_schema}.crm_loyalty_ledger
  GROUP BY customer_id, CAST(DATE_TRUNC('MONTH', business_date) AS DATE)
),
ly_receipts AS (
  SELECT
    s.customer_id,
    s.month,
    SUM(t.visits) AS visits_py,
    SUM(t.net_sales) AS net_sales_py
  FROM spine AS s
  CROSS JOIN bounds AS b
  JOIN ${catalog}.${gold_schema}.fct_sales_member_txn AS t
    ON t.customer_id = s.customer_id
   AND t.business_date BETWEEN ADD_MONTHS(s.month, -12)
                           AND ADD_MONTHS(LEAST(LAST_DAY(s.month), b.last_date), -12)
  GROUP BY s.customer_id, s.month
),
ly_points AS (
  SELECT
    s.customer_id,
    s.month,
    SUM(CASE WHEN l.entry_type = 'EARN' THEN l.points ELSE 0 END) AS points_earned_py,
    SUM(CASE WHEN l.entry_type = 'REDEEM' THEN -l.points ELSE 0 END) AS points_redeemed_py,
    SUM(CASE WHEN l.entry_type = 'EXPIRE' THEN -l.points ELSE 0 END) AS points_expired_py
  FROM spine AS s
  CROSS JOIN bounds AS b
  JOIN ${catalog}.${silver_schema}.crm_loyalty_ledger AS l
    ON l.customer_id = s.customer_id
   AND l.business_date BETWEEN ADD_MONTHS(s.month, -12)
                           AND ADD_MONTHS(LEAST(LAST_DAY(s.month), b.last_date), -12)
  GROUP BY s.customer_id, s.month
),
base AS (
  SELECT
    s.customer_id,
    s.month,
    s.home_store_id,
    s.region,
    CAST(s.month >= s.joined_month AND (s.erased_month IS NULL OR s.month < s.erased_month) AS INT) AS is_member,
    CAST(s.month = s.joined_month AS INT) AS is_new_member,
    CAST(s.month = s.erased_month AS INT) AS is_erased,
    COALESCE(r.visits, 0) AS visits,
    COALESCE(r.net_sales, 0) AS net_sales,
    COALESCE(r.units_sold, 0) AS units_sold,
    COALESCE(p.points_earned, 0) AS points_earned,
    COALESCE(p.points_redeemed, 0) AS points_redeemed,
    COALESCE(p.points_expired, 0) AS points_expired,
    COALESCE(p.points_reversed, 0) AS points_reversed,
    COALESCE(p.points_net, 0) AS points_net,
    CASE WHEN s.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(lr.visits_py, 0) END AS visits_py,
    CASE WHEN s.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(lr.net_sales_py, 0) END AS net_sales_py,
    CASE WHEN s.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(lp.points_earned_py, 0) END AS points_earned_py,
    CASE WHEN s.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(lp.points_redeemed_py, 0) END AS points_redeemed_py,
    CASE WHEN s.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(lp.points_expired_py, 0) END AS points_expired_py,
    b.first_month,
    s.month = b.last_month AS is_current_month
  FROM spine AS s
  CROSS JOIN bounds AS b
  LEFT JOIN receipts AS r ON r.customer_id = s.customer_id AND r.month = s.month
  LEFT JOIN points AS p ON p.customer_id = s.customer_id AND p.month = s.month
  LEFT JOIN ly_receipts AS lr ON lr.customer_id = s.customer_id AND lr.month = s.month
  LEFT JOIN ly_points AS lp ON lp.customer_id = s.customer_id AND lp.month = s.month
),
rolled AS (
  SELECT
    *,
    SUM(visits) OVER (PARTITION BY customer_id ORDER BY month ROWS BETWEEN 11 PRECEDING AND CURRENT ROW) AS visits_12m,
    COALESCE(
      SUM(points_earned - points_reversed) OVER (
        PARTITION BY customer_id ORDER BY month ROWS BETWEEN 12 PRECEDING AND 1 PRECEDING
      ), 0
    ) AS points_earned_prior_12m,
    SUM(points_net) OVER (PARTITION BY customer_id ORDER BY month ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS points_balance_end
  FROM base
),
flagged AS (
  SELECT
    *,
    CASE
      WHEN points_earned_prior_12m >= 2900 THEN 'GOLD'
      WHEN points_earned_prior_12m >= 1250 THEN 'SILVER'
      ELSE 'BASIC'
    END AS tier,
    CASE WHEN month >= ADD_MONTHS(first_month, 11)
         THEN CAST(is_member = 1 AND visits_12m > 0 AS INT) END AS active_12m,
    CASE WHEN month >= ADD_MONTHS(first_month, 11)
         THEN CAST(is_member = 1 AND visits_12m >= 2 AS INT) END AS is_repeat_12m
  FROM rolled
),
lagged AS (
  SELECT
    *,
    LAG(active_12m, 1) OVER w AS churn_base,
    LAG(is_member, 12) OVER w AS is_member_lag,
    LAG(is_new_member, 12) OVER w AS is_new_member_lag,
    LAG(active_12m, 12) OVER w AS active_12m_lag,
    LAG(is_repeat_12m, 12) OVER w AS is_repeat_12m_lag,
    LAG(points_balance_end, 12) OVER w AS balance_12m_ago
  FROM flagged
  WINDOW w AS (PARTITION BY customer_id ORDER BY month)
),
churn AS (
  SELECT
    *,
    CASE WHEN churn_base IS NOT NULL AND active_12m IS NOT NULL
         THEN CAST(churn_base = 1 AND active_12m = 0 AS INT) END AS churned
  FROM lagged
),
churn_lag AS (
  SELECT
    *,
    LAG(churned, 12) OVER (PARTITION BY customer_id ORDER BY month) AS churned_lag,
    LAG(churn_base, 12) OVER (PARTITION BY customer_id ORDER BY month) AS churn_base_lag
  FROM churn
)
SELECT
  customer_id,
  month,
  home_store_id,
  region,
  tier,
  is_member,
  is_new_member,
  is_erased,
  visits,
  net_sales,
  units_sold,
  points_earned,
  points_redeemed,
  points_expired,
  points_reversed,
  points_balance_end,
  active_12m,
  is_repeat_12m,
  churn_base,
  churned,
  is_current_month,
  CASE WHEN month >= ADD_MONTHS(first_month, 12) THEN COALESCE(is_member_lag, 0) END AS is_member_py,
  CASE WHEN month >= ADD_MONTHS(first_month, 12) THEN COALESCE(is_new_member_lag, 0) END AS is_new_member_py,
  CASE WHEN month >= ADD_MONTHS(first_month, 23) THEN COALESCE(active_12m_lag, 0) END AS active_12m_py,
  CASE WHEN month >= ADD_MONTHS(first_month, 23) THEN COALESCE(is_repeat_12m_lag, 0) END AS is_repeat_12m_py,
  CASE WHEN month >= ADD_MONTHS(first_month, 12) THEN COALESCE(balance_12m_ago, 0) END AS points_balance_end_py,
  churn_base_lag AS churn_base_py,
  churned_lag AS churned_py,
  visits_py,
  net_sales_py,
  points_earned_py,
  points_redeemed_py,
  points_expired_py
FROM churn_lag
