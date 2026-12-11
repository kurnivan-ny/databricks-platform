-- Range per physical store, product and month: is the product listed at the end of the
-- month, did it sell, and how much stock did the store carry of it. Products that were
-- never listed in a store have no rows.
--   * The source keeps only the current range row per store and product (is_listed,
--     listed_from, delisted_at), so month-end listing is rebuilt from it: a listed row counts
--     from listed_from; a delisted row (listed_from is empty then) counts from the store's
--     opening, or the start of the data, until delisted_at. An earlier delist-and-relist
--     cycle is therefore not visible, only the latest change.
--   * as_of_date is the month end (the latest sales day in the running month).
--   * units_sold and avg_stock_units come from fct_merchandising_sales_day (stock = the month's
--     average closing stock, in units).
-- *_py (the same store and product one year earlier) are added by the table builder.
WITH bounds AS (
  SELECT MIN(business_date) AS first_date, MAX(business_date) AS latest_date
  FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
),
months AS (
  SELECT CAST(m.month AS DATE) AS month, b.latest_date, b.first_date
  FROM bounds AS b
  LATERAL VIEW explode(
    sequence(CAST(DATE_TRUNC('MONTH', b.first_date) AS DATE),
             CAST(DATE_TRUNC('MONTH', b.latest_date) AS DATE), INTERVAL 1 MONTH)
  ) m AS month
),
pairs AS (
  SELECT
    a.store_id,
    a.product_id,
    a.is_listed,
    a.listed_from,
    a.delisted_at,
    s.region,
    COALESCE(a.listed_from, GREATEST(COALESCE(s.open_date, b.first_date), b.first_date)) AS range_start
  FROM ${catalog}.${silver_schema}.merchandising_assortment AS a
  JOIN ${catalog}.${gold_schema}.dim_store AS s
    ON s.store_id = a.store_id AND s.is_current AND NOT s.is_virtual
  CROSS JOIN bounds AS b
  WHERE a.is_listed OR a.delisted_at IS NOT NULL
),
sales AS (
  SELECT
    store_id,
    product_id,
    month,
    SUM(units_sold) AS units_sold,
    AVG(closing_stock) AS avg_stock_units
  FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
  GROUP BY store_id, product_id, month
),
grid AS (
  SELECT
    p.*,
    m.month,
    LEAST(last_day(m.month), m.latest_date) AS as_of_date,
    CASE
      WHEN p.is_listed THEN p.range_start <= LEAST(last_day(m.month), m.latest_date)
      ELSE p.range_start <= LEAST(last_day(m.month), m.latest_date)
           AND p.delisted_at > LEAST(last_day(m.month), m.latest_date)
    END AS is_listed_at
  FROM pairs AS p
  JOIN months AS m ON m.month >= CAST(DATE_TRUNC('MONTH', p.range_start) AS DATE)
)
SELECT
  g.month,
  g.store_id,
  g.region,
  g.product_id,
  g.as_of_date,
  CAST(g.is_listed_at AS INT) AS listed_skus,
  CAST(g.is_listed_at AND COALESCE(x.units_sold, 0) > 0 AS INT) AS sold_skus,
  CAST(COALESCE(g.is_listed AND DATE_TRUNC('MONTH', g.listed_from) = g.month, FALSE) AS INT) AS skus_added,
  CAST(COALESCE(NOT g.is_listed AND DATE_TRUNC('MONTH', g.delisted_at) = g.month, FALSE) AS INT) AS skus_dropped,
  CAST(COALESCE(x.units_sold, 0) AS BIGINT) AS units_sold,
  CAST(x.avg_stock_units AS DECIMAL(14, 2)) AS avg_stock_units,
  g.month = CAST(DATE_TRUNC('MONTH', b.latest_date) AS DATE) AS is_current_month
FROM grid AS g
CROSS JOIN bounds AS b
LEFT JOIN sales AS x
  ON x.store_id = g.store_id AND x.product_id = g.product_id AND x.month = g.month
