-- Additive sales measures per store, business day and hour of the day (phase 13.2), for peak-hour
-- analysis. STORE channel only (physical stores): online has no opening hours, and the door
-- counters only count whole days, so there is no hourly traffic.
--   hour       : hour of the receipt timestamp (the simulator's clock is naive UTC like every timestamp)
--   spine      : every store-day with receipts x every hour that has a line anywhere, so a quiet hour is
--                a row with 0 (the last-year join then finds it too)
--   transactions / units count SALE receipts only, returns land in the hour of the return receipt;
--   so the sum over the hours of a day equals fct_sales_store_day (STORE channel), checked by a job check.
--   is_peak_hour    : the hour with the highest net sales of the store-day (the earlier hour on a tie)
--   active_hours    : 1 when the hour has at least one sale receipt (the denominator of sales per hour)
--   peak_net_sales  : net sales of the peak hour (0 on the other hours), so peak share = peak / net sales
--   *_py            : same store, hour and weekday last year (dim_date.comparable_date_ly); NULL when the store
--                     had not traded yet on that day
--   season, weekday : season from gold.dim_date; weekday is '1 Mon' ... '7 Sun' (sorts in week order)
WITH lines AS (
  SELECT
    store_id,
    business_date,
    HOUR(txn_ts) AS hour,
    SUM(CASE WHEN txn_type = 'SALE' THEN gross_amount ELSE 0 END) AS gross_sales,
    SUM(CASE WHEN txn_type = 'SALE' THEN discount_amount ELSE 0 END) AS discounts,
    SUM(CASE WHEN txn_type = 'RETURN' THEN net_amount ELSE 0 END) AS returns,
    SUM(CASE WHEN txn_type = 'SALE' THEN quantity ELSE 0 END) AS units_sold,
    COUNT(DISTINCT CASE WHEN txn_type = 'SALE' THEN txn_id END) AS transactions
  FROM ${catalog}.${silver_schema}.sales_transaction_lines
  WHERE channel = 'STORE'
  GROUP BY store_id, business_date, HOUR(txn_ts)
),
store_days AS (
  SELECT DISTINCT store_id, business_date FROM lines
),
hours AS (
  SELECT DISTINCT hour FROM lines
),
cells AS (
  SELECT
    d.store_id,
    d.business_date,
    h.hour,
    COALESCE(l.gross_sales, 0) AS gross_sales,
    COALESCE(l.discounts, 0) AS discounts,
    COALESCE(l.returns, 0) AS returns,
    COALESCE(l.gross_sales, 0) - COALESCE(l.discounts, 0) - COALESCE(l.returns, 0) AS net_sales,
    COALESCE(l.units_sold, 0) AS units_sold,
    COALESCE(l.transactions, 0) AS transactions
  FROM store_days AS d
  CROSS JOIN hours AS h
  LEFT JOIN lines AS l
    ON l.store_id = d.store_id AND l.business_date = d.business_date AND l.hour = h.hour
),
ranked AS (
  SELECT
    *,
    ROW_NUMBER() OVER (PARTITION BY store_id, business_date ORDER BY net_sales DESC, hour) = 1
      AND net_sales > 0 AS is_peak_hour
  FROM cells
),
first_day AS (
  SELECT store_id, MIN(business_date) AS first_date FROM store_days GROUP BY store_id
)
SELECT
  r.store_id,
  r.business_date,
  r.hour,
  CAST(DATE_TRUNC('MONTH', r.business_date) AS DATE) AS month,
  s.region,
  c.season,
  CONCAT(CAST(WEEKDAY(r.business_date) + 1 AS STRING), ' ', DATE_FORMAT(r.business_date, 'E')) AS weekday,
  c.is_weekend,
  r.gross_sales,
  r.discounts,
  r.returns,
  r.net_sales,
  r.units_sold,
  r.transactions,
  r.is_peak_hour,
  CASE WHEN r.transactions > 0 THEN 1 ELSE 0 END AS active_hours,
  CASE WHEN r.is_peak_hour THEN r.net_sales ELSE 0 END AS peak_net_sales,
  CASE WHEN f.first_date <= c.comparable_date_ly THEN COALESCE(p.net_sales, 0) END AS net_sales_py,
  CASE WHEN f.first_date <= c.comparable_date_ly THEN COALESCE(p.units_sold, 0) END AS units_sold_py,
  CASE WHEN f.first_date <= c.comparable_date_ly THEN COALESCE(p.transactions, 0) END AS transactions_py,
  CASE WHEN f.first_date <= c.comparable_date_ly
    THEN COALESCE(CASE WHEN p.is_peak_hour THEN p.net_sales ELSE 0 END, 0) END AS peak_net_sales_py,
  CASE WHEN f.first_date <= c.comparable_date_ly
    THEN COALESCE(CASE WHEN p.transactions > 0 THEN 1 ELSE 0 END, 0) END AS active_hours_py
FROM ranked AS r
JOIN ${catalog}.${gold_schema}.dim_store AS s
  ON s.store_id = r.store_id AND s.is_current
JOIN ${catalog}.${gold_schema}.dim_date AS c
  ON c.date = r.business_date
JOIN first_day AS f
  ON f.store_id = r.store_id
LEFT JOIN ranked AS p
  ON p.store_id = r.store_id AND p.business_date = c.comparable_date_ly AND p.hour = r.hour
