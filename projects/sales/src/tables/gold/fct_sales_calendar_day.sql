-- Net sales per physical store and business day with the holiday calendar and a Lebaran-aligned last year
-- (phase 13.2). STORE channel, physical stores only (like the store KPIs); the existing day and month facts
-- and their *_py / YoY measures are unchanged, this fact adds the aligned variants next to them.
--   Lebaran moves about 11 days earlier every year, so the same date or weekday last year compares Lebaran with a
--   normal week. Inside the Ramadan / Lebaran window (dim_date.lebaran_aligned_date_ly is set) last year is
--   the day with the same offset from Idul Fitri; outside it, the same weekday (dim_date.comparable_date_ly).
--   ly_date_aligned   : COALESCE(lebaran_aligned_date_ly, comparable_date_ly); ly_basis says which one was used
--   net_sales_py_aligned : net sales of the store on ly_date_aligned
--   net_sales_py_weekday : net sales of the store on comparable_date_ly (the plain same-weekday last year)
--   Both *_py are NULL when the store had not traded yet on that day (and for 2025: the source has no 2024
--   calendar) and 0 when it had but was closed. A closed day (Lebaran) has no row, so it has no row to compare.
--   is_comparable     : the store's comparable flag of the month (fct_sales_store_month), so "new store" = not yet comparable
--   season, holiday_name, is_ramadan, is_lebaran, is_payday_window, is_weekend : from gold.dim_date
WITH daily AS (
  SELECT
    store_id,
    business_date,
    region,
    net_sales,
    transactions,
    units_sold
  FROM ${catalog}.${gold_schema}.fct_sales_store_day
  WHERE channel = 'STORE' AND NOT is_virtual
),
first_day AS (
  SELECT store_id, MIN(business_date) AS first_date FROM daily GROUP BY store_id
)
SELECT
  d.store_id,
  d.business_date,
  CAST(DATE_TRUNC('MONTH', d.business_date) AS DATE) AS month,
  d.region,
  c.season,
  c.holiday_name,
  c.is_ramadan,
  c.is_lebaran,
  c.is_payday_window,
  c.is_weekend,
  COALESCE(m.is_comparable, false) AS is_comparable,
  d.net_sales,
  d.transactions,
  d.units_sold,
  COALESCE(c.lebaran_aligned_date_ly, c.comparable_date_ly) AS ly_date_aligned,
  CASE WHEN c.lebaran_aligned_date_ly IS NOT NULL THEN 'LEBARAN_ALIGNED' ELSE 'SAME_WEEKDAY' END AS ly_basis,
  CASE WHEN f.first_date <= COALESCE(c.lebaran_aligned_date_ly, c.comparable_date_ly)
    THEN COALESCE(a.net_sales, 0) END AS net_sales_py_aligned,
  CASE WHEN f.first_date <= COALESCE(c.lebaran_aligned_date_ly, c.comparable_date_ly)
    THEN COALESCE(a.transactions, 0) END AS transactions_py_aligned,
  CASE WHEN f.first_date <= c.comparable_date_ly THEN COALESCE(w.net_sales, 0) END AS net_sales_py_weekday,
  CASE WHEN f.first_date <= c.comparable_date_ly THEN COALESCE(w.transactions, 0) END AS transactions_py_weekday
FROM daily AS d
JOIN ${catalog}.${gold_schema}.dim_date AS c ON c.date = d.business_date
JOIN first_day AS f ON f.store_id = d.store_id
LEFT JOIN ${catalog}.${gold_schema}.fct_sales_store_month AS m
  ON m.store_id = d.store_id AND m.month = CAST(DATE_TRUNC('MONTH', d.business_date) AS DATE)
LEFT JOIN daily AS a
  ON a.store_id = d.store_id
 AND a.business_date = COALESCE(c.lebaran_aligned_date_ly, c.comparable_date_ly)
LEFT JOIN daily AS w
  ON w.store_id = d.store_id AND w.business_date = c.comparable_date_ly
