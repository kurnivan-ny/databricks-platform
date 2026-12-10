-- Calendar dimension, one row per day from 2024-01-01 to 2027-12-31.
--   ly_date     : the same calendar day one year earlier (like-for-like last year)
--   month_ly    : first day of the same month one year earlier
--   day_of_week : 1 = Sunday ... 7 = Saturday (Spark dayofweek)
WITH days AS (
  SELECT EXPLODE(SEQUENCE(DATE'2024-01-01', DATE'2027-12-31', INTERVAL 1 DAY)) AS date
)
SELECT
  date,
  CAST(DATE_TRUNC('MONTH', date) AS DATE) AS month,
  YEAR(date) AS year,
  QUARTER(date) AS quarter,
  WEEKOFYEAR(date) AS iso_week,
  DAYOFWEEK(date) AS day_of_week,
  DAYOFWEEK(date) IN (1, 7) AS is_weekend,
  ADD_MONTHS(date, -12) AS ly_date,
  ADD_MONTHS(CAST(DATE_TRUNC('MONTH', date) AS DATE), -12) AS month_ly
FROM days
