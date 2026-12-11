-- Store labour against demand per store and day: hours worked and labour cost (from
-- fct_store_ops_shift_day, summed over roles) next to the store's net sales, receipts, units and
-- door-counter traffic (from the sales project's fct_sales_store_day, STORE channel only; online
-- orders have no staff or door counter). One row per store on EVERY day of the shift fact
-- (zero-filled), so each day has a last-year row.
-- This is the fact finance reads for the P&L staff cost: labour_cost of a store and month is the
-- sum of its days (the simulator derives the source STAFF expense from the same shifts).
-- Ratios (sales per labour hour, labour cost % of sales, visitors per hour, conversion) are
-- ratios of sums in the metric view. labour_cost is confidential (ABAC mask).
WITH labour AS (
  SELECT
    store_id,
    work_date,
    SUM(scheduled_hours) AS scheduled_hours,
    SUM(worked_hours) AS worked_hours,
    SUM(paid_hours) AS paid_hours,
    SUM(labour_cost) AS labour_cost,
    MAX(is_current_month) AS is_current_month
  FROM ${catalog}.${gold_schema}.fct_store_ops_shift_day
  GROUP BY store_id, work_date
),
sales AS (
  SELECT
    store_id,
    business_date,
    SUM(net_sales) AS net_sales,
    SUM(transactions) AS transactions,
    SUM(units_sold) AS units_sold,
    SUM(traffic) AS traffic
  FROM ${catalog}.${gold_schema}.fct_sales_store_day
  WHERE channel = 'STORE'
  GROUP BY store_id, business_date
)
SELECT
  l.work_date,
  CAST(date_trunc('MONTH', l.work_date) AS DATE) AS month,
  l.store_id,
  s.region,
  CAST(l.scheduled_hours AS DOUBLE) AS scheduled_hours,
  CAST(l.worked_hours AS DOUBLE) AS worked_hours,
  CAST(l.paid_hours AS DOUBLE) AS paid_hours,
  CAST(l.labour_cost AS DECIMAL(18, 4)) AS labour_cost,
  CAST(COALESCE(x.net_sales, 0) AS DECIMAL(18, 2)) AS net_sales,
  CAST(COALESCE(x.transactions, 0) AS BIGINT) AS transactions,
  CAST(COALESCE(x.units_sold, 0) AS BIGINT) AS units_sold,
  CAST(COALESCE(x.traffic, 0) AS BIGINT) AS traffic,
  l.is_current_month
FROM labour AS l
LEFT JOIN sales AS x ON x.store_id = l.store_id AND x.business_date = l.work_date
LEFT JOIN ${catalog}.${gold_schema}.dim_store AS s ON s.store_id = l.store_id AND s.is_current
