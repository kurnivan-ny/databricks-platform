-- Campaign results per month sent, region, channel and segment, rolled up from
-- fct_crm_campaign, with last year. Source of the campaign KPI cards and trends; the
-- per-campaign fact keeps the campaign list.
--   Counts are sums of members, so a campaign sent to several regions is not double
--   counted. A campaign still inside its 7-day response window has no responses yet:
--   closed_cost is the cost of campaigns with a closed window (the base of return on spend and
--   of the CAC). acquired = responders whose converted purchase was their first ever.
-- *_py: campaigns sent on the same calendar days one year earlier (like-for-like for the
-- running month); NULL = less than a year of data.
WITH campaigns AS (
  SELECT * FROM ${catalog}.${gold_schema}.fct_crm_campaign
),
bounds AS (
  SELECT
    CAST(DATE_TRUNC('MONTH', MIN(sent_date)) AS DATE) AS first_month,
    MAX(sent_date) AS last_sent
  FROM campaigns
),
monthly AS (
  SELECT
    month,
    region,
    channel,
    segment,
    SUM(contacted) AS contacted,
    SUM(opened) AS opened,
    SUM(responded) AS responded,
    SUM(attributed_net_sales) AS attributed_net_sales,
    SUM(acquired) AS acquired,
    SUM(cost_allocated) AS cost_allocated,
    SUM(CASE WHEN window_closed THEN cost_allocated ELSE 0 END) AS closed_cost
  FROM campaigns
  GROUP BY month, region, channel, segment
),
ly AS (
  SELECT
    m.month,
    m.region,
    m.channel,
    m.segment,
    SUM(c.contacted) AS contacted_py,
    SUM(c.opened) AS opened_py,
    SUM(c.responded) AS responded_py,
    SUM(c.attributed_net_sales) AS attributed_net_sales_py,
    SUM(c.acquired) AS acquired_py,
    SUM(c.cost_allocated) AS cost_allocated_py,
    SUM(CASE WHEN c.window_closed THEN c.cost_allocated ELSE 0 END) AS closed_cost_py
  FROM monthly AS m
  CROSS JOIN bounds AS b
  JOIN campaigns AS c
    ON c.region <=> m.region
   AND c.channel = m.channel
   AND c.segment = m.segment
   AND c.sent_date BETWEEN ADD_MONTHS(m.month, -12)
                       AND ADD_MONTHS(LEAST(LAST_DAY(m.month), b.last_sent), -12)
  GROUP BY m.month, m.region, m.channel, m.segment
)
SELECT
  m.month,
  m.region,
  m.channel,
  m.segment,
  m.contacted,
  m.opened,
  m.responded,
  m.attributed_net_sales,
  m.acquired,
  m.cost_allocated,
  m.closed_cost,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(l.contacted_py, 0) END AS contacted_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(l.opened_py, 0) END AS opened_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(l.responded_py, 0) END AS responded_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(l.attributed_net_sales_py, 0) END AS attributed_net_sales_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(l.acquired_py, 0) END AS acquired_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(l.cost_allocated_py, 0) END AS cost_allocated_py,
  CASE WHEN m.month >= ADD_MONTHS(b.first_month, 12) THEN COALESCE(l.closed_cost_py, 0) END AS closed_cost_py,
  m.month = MAX(m.month) OVER () AS is_current_month
FROM monthly AS m
CROSS JOIN bounds AS b
LEFT JOIN ly AS l
  ON l.month = m.month AND l.region <=> m.region AND l.channel = m.channel AND l.segment = m.segment
