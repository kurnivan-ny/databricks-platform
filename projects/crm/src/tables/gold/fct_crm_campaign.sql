-- Campaign results per campaign and region of the contacted members' home store.
-- The source writes responses when the 7-day window has closed, so a campaign still inside
-- its window has one row with no contacted members (window_closed = FALSE).
--   contacted         members who received the message (one response row each)
--   opened            members who opened it
--   responded         members who bought inside the window (converted_txn_id)
--   attributed_net_sales  net sales of those first purchases (member receipts of the sales
--                     project). Not incremental: there is no holdout group to compare with.
--   acquired          responders whose converted purchase is their first receipt ever: members
--                     the campaign brought to their first purchase (base of the CAC)
--   cost_allocated    campaign cost split by share of contacted members (confidential)
-- region is the home store's region (ABAC row filter); a campaign does not repeat per user.
WITH first_purchase AS (
  SELECT txn_id
  FROM (
    SELECT
      txn_id,
      ROW_NUMBER() OVER (PARTITION BY customer_id ORDER BY business_date, txn_id) AS purchase_no
    FROM ${catalog}.${gold_schema}.fct_sales_member_txn
    WHERE visits > 0
  )
  WHERE purchase_no = 1
),
responses AS (
  SELECT
    r.campaign_id,
    c.region,
    COUNT(*) AS contacted,
    SUM(CASE WHEN r.opened THEN 1 ELSE 0 END) AS opened,
    SUM(CASE WHEN r.converted_txn_id IS NOT NULL THEN 1 ELSE 0 END) AS responded,
    SUM(COALESCE(t.net_sales, 0)) AS attributed_net_sales,
    SUM(CASE WHEN f.txn_id IS NOT NULL THEN 1 ELSE 0 END) AS acquired
  FROM ${catalog}.${silver_schema}.crm_campaign_responses AS r
  LEFT JOIN ${catalog}.${gold_schema}.dim_customer AS c
    ON c.customer_id = r.customer_id AND c.is_current
  LEFT JOIN ${catalog}.${gold_schema}.fct_sales_member_txn AS t
    ON t.txn_id = r.converted_txn_id
  LEFT JOIN first_purchase AS f
    ON f.txn_id = r.converted_txn_id
  GROUP BY r.campaign_id, c.region
),
totals AS (
  SELECT campaign_id, SUM(contacted) AS total_contacted
  FROM responses
  GROUP BY campaign_id
)
SELECT
  k.campaign_id,
  k.campaign_name,
  k.channel,
  k.segment,
  k.sent_date,
  CAST(DATE_TRUNC('MONTH', k.sent_date) AS DATE) AS month,
  r.region,
  tt.campaign_id IS NOT NULL AS window_closed,
  COALESCE(r.contacted, 0) AS contacted,
  COALESCE(r.opened, 0) AS opened,
  COALESCE(r.responded, 0) AS responded,
  COALESCE(r.attributed_net_sales, 0) AS attributed_net_sales,
  COALESCE(r.acquired, 0) AS acquired,
  CAST(
    k.cost * COALESCE(r.contacted / NULLIF(tt.total_contacted, 0), 1) AS DECIMAL(18, 6)
  ) AS cost_allocated,
  CAST(DATE_TRUNC('MONTH', k.sent_date) AS DATE) = MAX(CAST(DATE_TRUNC('MONTH', k.sent_date) AS DATE)) OVER () AS is_current_month
FROM ${catalog}.${silver_schema}.crm_campaigns AS k
LEFT JOIN responses AS r ON r.campaign_id = k.campaign_id
LEFT JOIN totals AS tt ON tt.campaign_id = k.campaign_id
