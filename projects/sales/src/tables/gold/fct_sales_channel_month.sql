-- Base measures per store, month and channel (phase 8; source of the sales_channel_metrics
-- metric view): the STORE and the ONLINE channel side by side, so online share, online AOV and
-- the click-and-collect share are ratios of sums in one view. fct_sales_store_month stays
-- STORE only (store KPIs and SSSG keep their meaning); this fact is not a store KPI source and
-- has no traffic, selling area or comparable flag.
--   ONLINE rows book to the fulfilling store, or to the virtual store S900 Online (no region:
--   a region-restricted user does not see S900 rows)
--   *_py : same store, channel and calendar days one year earlier (like-for-like, so the
--          current partial month is compared with the same days last year)
WITH monthly AS (
  SELECT
    store_id,
    month,
    channel,
    region,
    MAX(business_date) AS last_business_date,
    SUM(gross_sales) AS gross_sales,
    SUM(discounts) AS discounts,
    SUM(returns) AS returns,
    SUM(net_sales) AS net_sales,
    SUM(units_sold) AS units_sold,
    SUM(transactions) AS transactions,
    SUM(return_transactions) AS return_transactions,
    SUM(click_collect_transactions) AS click_collect_transactions
  FROM ${catalog}.${gold_schema}.fct_sales_store_day
  GROUP BY store_id, month, channel, region
),
prior_year AS (
  SELECT
    m.store_id,
    m.month,
    m.channel,
    SUM(d.gross_sales) AS gross_sales_py,
    SUM(d.discounts) AS discounts_py,
    SUM(d.returns) AS returns_py,
    SUM(d.net_sales) AS net_sales_py,
    SUM(d.units_sold) AS units_sold_py,
    SUM(d.transactions) AS transactions_py,
    SUM(d.return_transactions) AS return_transactions_py,
    SUM(d.click_collect_transactions) AS click_collect_transactions_py
  FROM monthly AS m
  JOIN ${catalog}.${gold_schema}.fct_sales_store_day AS d
    ON d.store_id = m.store_id
   AND d.channel = m.channel
   AND d.business_date BETWEEN ADD_MONTHS(m.month, -12) AND ADD_MONTHS(m.last_business_date, -12)
  GROUP BY m.store_id, m.month, m.channel
)
SELECT
  f.store_id,
  f.month,
  f.channel,
  f.region,
  f.last_business_date,
  f.gross_sales,
  f.discounts,
  f.returns,
  f.net_sales,
  f.units_sold,
  f.transactions,
  f.return_transactions,
  f.click_collect_transactions,
  p.gross_sales_py,
  p.discounts_py,
  p.returns_py,
  p.net_sales_py,
  p.units_sold_py,
  p.transactions_py,
  p.return_transactions_py,
  p.click_collect_transactions_py
FROM monthly AS f
LEFT JOIN prior_year AS p
  ON p.store_id = f.store_id AND p.month = f.month AND p.channel = f.channel
