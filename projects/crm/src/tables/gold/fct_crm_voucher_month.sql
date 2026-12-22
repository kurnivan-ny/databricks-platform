-- O2O vouchers per month issued, issuing store, campaign, voucher type and redemption channel.
-- One row per group of vouchers; a cohort view: a voucher counts in the month it was issued,
-- including what is redeemed or expires later.
--   redemption_channel  STORE or ONLINE = channel of the receipt it was redeemed on;
--                       'Not redeemed' = still active or expired; a voucher is active until it expires or a
--                       redemption row exists
--   issuing_channel     STORE (checkout, loyalty) or ONLINE (app, cart); store_id is the
--                       issuing store (S900 for online vouchers)
--   redeemed_cross      redeemed in the other channel (online to store, store to online)
--   discount_cost       the voucher discount of the redemptions: it is already part of the
--                       line discounts of the receipt, so net sales are after it
--   baseline_basket_sales   average net sales of the member's earlier receipts (90 days
--                       before, without voucher receipts), for redemptions where there is one;
--                       redeemed_net_sales_with_baseline are the same receipts' net sales,
--                       so their difference is the basket uplift of voucher users
--   *_py: same keys, vouchers issued on the same calendar days one year earlier
--         (like-for-like for the running month); NULL = less than a year of data.
WITH redemption_txns AS (
  SELECT txn_id FROM ${catalog}.${silver_schema}.crm_voucher_redemptions
),
vch AS (
  SELECT
    v.voucher_id,
    v.customer_id,
    v.campaign_id,
    v.issuing_channel,
    v.issuing_store_id AS store_id,
    v.voucher_type,
    v.issue_date,
    CAST(DATE_TRUNC('MONTH', v.issue_date) AS DATE) AS month,
    COALESCE(r.redemption_channel, 'Not redeemed') AS redemption_channel,
    CASE WHEN r.voucher_id IS NOT NULL THEN 1 ELSE 0 END AS is_redeemed,
    CASE WHEN r.voucher_id IS NULL AND v.status = 'EXPIRED' THEN 1 ELSE 0 END AS is_expired,
    CASE WHEN r.voucher_id IS NULL AND v.status <> 'EXPIRED' THEN 1 ELSE 0 END AS is_active,
    CASE WHEN r.voucher_id IS NOT NULL AND r.redemption_channel <> v.issuing_channel
         THEN 1 ELSE 0 END AS is_cross,
    CASE WHEN v.issuing_channel = 'ONLINE' AND r.redemption_channel = 'STORE'
         THEN 1 ELSE 0 END AS is_online_to_store,
    CASE WHEN v.issuing_channel = 'STORE' AND r.redemption_channel = 'ONLINE'
         THEN 1 ELSE 0 END AS is_store_to_online,
    COALESCE(r.discount_amount, 0) AS discount_cost,
    COALESCE(t.net_sales, 0) AS redeemed_net_sales,
    DATEDIFF(r.business_date, v.issue_date) AS days_to_redeem,
    r.business_date AS redeemed_date
  FROM ${catalog}.${silver_schema}.crm_vouchers AS v
  LEFT JOIN ${catalog}.${silver_schema}.crm_voucher_redemptions AS r
    ON r.voucher_id = v.voucher_id
  LEFT JOIN ${catalog}.${gold_schema}.fct_sales_member_txn AS t
    ON t.txn_id = r.txn_id
),
baseline AS (
  SELECT
    v.voucher_id,
    AVG(m.net_sales) AS baseline_basket
  FROM vch AS v
  JOIN ${catalog}.${gold_schema}.fct_sales_member_txn AS m
    ON m.customer_id = v.customer_id
   AND m.txn_type = 'SALE'
   AND m.business_date >= DATE_SUB(v.redeemed_date, 90)
   AND m.business_date < v.redeemed_date
  LEFT JOIN redemption_txns AS x ON x.txn_id = m.txn_id
  WHERE v.is_redeemed = 1 AND x.txn_id IS NULL
  GROUP BY v.voucher_id
),
scored AS (
  SELECT v.*, b.baseline_basket
  FROM vch AS v
  LEFT JOIN baseline AS b ON b.voucher_id = v.voucher_id
),
bounds AS (
  SELECT CAST(DATE_TRUNC('MONTH', MIN(issue_date)) AS DATE) AS first_month, MAX(issue_date) AS last_date
  FROM vch
),
monthly AS (
  SELECT
    month,
    store_id,
    campaign_id,
    issuing_channel,
    voucher_type,
    redemption_channel,
    COUNT(*) AS vouchers,
    SUM(is_redeemed) AS redeemed,
    SUM(is_expired) AS expired,
    SUM(is_active) AS active,
    SUM(is_cross) AS redeemed_cross,
    SUM(is_online_to_store) AS redeemed_online_to_store,
    SUM(is_store_to_online) AS redeemed_store_to_online,
    SUM(discount_cost) AS discount_cost,
    SUM(redeemed_net_sales) AS redeemed_net_sales,
    SUM(CASE WHEN baseline_basket IS NOT NULL THEN 1 ELSE 0 END) AS redeemed_with_baseline,
    SUM(CASE WHEN baseline_basket IS NOT NULL THEN redeemed_net_sales ELSE 0 END)
      AS redeemed_net_sales_with_baseline,
    SUM(COALESCE(baseline_basket, 0)) AS baseline_basket_sales,
    SUM(COALESCE(days_to_redeem, 0)) AS days_to_redeem
  FROM scored
  GROUP BY month, store_id, campaign_id, issuing_channel, voucher_type, redemption_channel
),
ly AS (
  SELECT
    m.month,
    m.store_id,
    m.campaign_id,
    m.issuing_channel,
    m.voucher_type,
    m.redemption_channel,
    COUNT(s.voucher_id) AS vouchers_py,
    COALESCE(SUM(s.is_redeemed), 0) AS redeemed_py,
    COALESCE(SUM(s.is_expired), 0) AS expired_py,
    COALESCE(SUM(s.is_cross), 0) AS redeemed_cross_py,
    COALESCE(SUM(s.discount_cost), 0) AS discount_cost_py,
    COALESCE(SUM(s.redeemed_net_sales), 0) AS redeemed_net_sales_py
  FROM monthly AS m
  CROSS JOIN bounds AS b
  LEFT JOIN scored AS s
    ON s.store_id = m.store_id
   AND s.campaign_id = m.campaign_id
   AND s.issuing_channel = m.issuing_channel
   AND s.voucher_type = m.voucher_type
   AND s.redemption_channel = m.redemption_channel
   AND s.issue_date BETWEEN ADD_MONTHS(m.month, -12)
                        AND ADD_MONTHS(LEAST(LAST_DAY(m.month), b.last_date), -12)
  GROUP BY m.month, m.store_id, m.campaign_id, m.issuing_channel, m.voucher_type, m.redemption_channel
)
SELECT
  m.month,
  m.store_id,
  s.region,
  m.campaign_id,
  m.issuing_channel,
  m.voucher_type,
  m.redemption_channel,
  m.vouchers,
  m.redeemed,
  m.expired,
  m.active,
  m.redeemed_cross,
  m.redeemed_online_to_store,
  m.redeemed_store_to_online,
  m.discount_cost,
  m.redeemed_net_sales,
  m.redeemed_with_baseline,
  m.redeemed_net_sales_with_baseline,
  m.baseline_basket_sales,
  m.days_to_redeem,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN l.vouchers_py END AS vouchers_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN l.redeemed_py END AS redeemed_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN l.expired_py END AS expired_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN l.redeemed_cross_py END AS redeemed_cross_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN l.discount_cost_py END AS discount_cost_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN l.redeemed_net_sales_py END
    AS redeemed_net_sales_py,
  m.month = MAX(m.month) OVER () AS is_current_month
FROM monthly AS m
CROSS JOIN bounds AS b
LEFT JOIN ly AS l
  ON l.month = m.month
 AND l.store_id = m.store_id
 AND l.campaign_id = m.campaign_id
 AND l.issuing_channel = m.issuing_channel
 AND l.voucher_type = m.voucher_type
 AND l.redemption_channel = m.redemption_channel
LEFT JOIN ${catalog}.${gold_schema}.dim_store AS s
  ON s.store_id = m.store_id AND s.is_current
