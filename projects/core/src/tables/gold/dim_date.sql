-- Calendar dimension, one row per day from 2024-01-01 to 2027-12-31.
--   ly_date     : the same calendar day one year earlier (like-for-like last year)
--   month_ly    : first day of the same month one year earlier
--   day_of_week : 1 = Sunday ... 7 = Saturday (Spark dayofweek)
-- Phase 13.1 adds the fiscal calendar and the Indonesian holiday calendar. Both come from the
-- source tables (silver core_fiscal_calendar / core_holidays, 2025-2027), nothing is hard-coded.
-- The source starts on 2025-01-01, so every 2024 row has NULL in all columns marked (source).
--   fiscal_*, period_454*, quarter_454, week_of_period_454, comparable_date_ly (source): Monday-Sunday
--     fiscal weeks, 4-5-4 periods and the same fiscal week and weekday last year. Group weeks by
--     fiscal_week_year (not fiscal_year) at the turn of the year.
--   holiday_name    : the main holiday of the day (stores closed first, then religious, national,
--     shopping event), holiday_names lists all of them separated by ' / ', holiday_codes the codes.
--     School holidays are not named here (see is_school_holiday).
--   is_holiday      : a religious or national day off, cuti bersama included (not Start of Ramadan).
--   lebaran_day_offset : days from Idul Fitri day 1 (0 = day 1), only from -45 to +21, else NULL.
--   lebaran_aligned_date_ly : last year's date with the same lebaran_day_offset (NULL outside the
--     window, and for 2025 because the source has no 2024 Lebaran).
--   is_thr_window   : THR weeks, 14 to 7 days before Idul Fitri day 1.
--   is_payday_window: tanggal muda (day 25 to day 5), is_tanggal_tua: day 18 to 24.
--   season          : LEBARAN (offset 0..7), POST_LEBARAN (8..21), RAMADAN (Ramadan start up to the
--     day before Idul Fitri), else HARBOLNAS (9.9, 11.11, 12.12), DECEMBER, NORMAL.
WITH days AS (
  SELECT EXPLODE(SEQUENCE(DATE'2024-01-01', DATE'2027-12-31', INTERVAL 1 DAY)) AS date
),
holiday_day AS (
  SELECT
    holiday_date,
    ARRAY_SORT(COLLECT_LIST(NAMED_STRUCT(
      'priority', CASE
        WHEN is_store_closed THEN 0 WHEN holiday_type = 'RELIGIOUS' THEN 1
        WHEN holiday_type = 'NATIONAL' THEN 2 ELSE 3 END,
      'code', holiday_code,
      'name', holiday_name)) FILTER (WHERE holiday_type <> 'SCHOOL')) AS named,
    BOOL_OR(holiday_type IN ('RELIGIOUS', 'NATIONAL') AND holiday_code <> 'RAMADAN_START') AS is_holiday,
    BOOL_OR(is_store_closed) AS is_store_closed,
    BOOL_OR(reduced_hours) AS is_reduced_hours,
    BOOL_OR(holiday_code = 'IDUL_FITRI') AS is_lebaran,
    BOOL_OR(holiday_code IN ('IDUL_FITRI_CUTI', 'CHRISTMAS_CUTI')) AS is_cuti_bersama,
    BOOL_OR(holiday_code = 'SHOP_99') AS is_shop_99,
    BOOL_OR(holiday_code = 'SHOP_1111') AS is_shop_1111,
    BOOL_OR(holiday_code = 'SHOP_1212') AS is_shop_1212,
    BOOL_OR(holiday_type = 'SCHOOL' AND holiday_code <> 'BACK_TO_SCHOOL') AS is_school_holiday,
    BOOL_OR(holiday_code = 'BACK_TO_SCHOOL') AS is_back_to_school
  FROM ${catalog}.${silver_schema}.core_holidays
  GROUP BY holiday_date
),
lebaran AS (
  SELECT YEAR(holiday_date) AS year, MIN(holiday_date) AS day1
  FROM ${catalog}.${silver_schema}.core_holidays
  WHERE holiday_code = 'IDUL_FITRI'
  GROUP BY YEAR(holiday_date)
),
ramadan AS (
  SELECT YEAR(holiday_date) AS year, MIN(holiday_date) AS start_date
  FROM ${catalog}.${silver_schema}.core_holidays
  WHERE holiday_code = 'RAMADAN_START'
  GROUP BY YEAR(holiday_date)
),
base AS (
  SELECT
    d.date,
    f.date IS NOT NULL AS covered,
    f.fiscal_year,
    f.fiscal_quarter,
    f.fiscal_month,
    f.fiscal_week,
    f.fiscal_week_year,
    f.fiscal_week_start,
    f.fiscal_week_end,
    f.days_in_fiscal_week,
    f.fiscal_year_weeks,
    f.is_53_week_year,
    f.period_454,
    f.quarter_454,
    f.period_454_start,
    f.period_454_end,
    f.week_of_period_454,
    f.comparable_date_ly,
    h.named,
    h.is_holiday,
    h.is_store_closed,
    h.is_reduced_hours,
    h.is_lebaran,
    h.is_cuti_bersama,
    h.is_shop_99,
    h.is_shop_1111,
    h.is_shop_1212,
    h.is_school_holiday,
    h.is_back_to_school,
    DATEDIFF(d.date, l.day1) AS raw_offset,
    l_ly.day1 AS lebaran_ly,
    d.date >= r.start_date AND d.date < l.day1 AS in_ramadan
  FROM days AS d
  LEFT JOIN ${catalog}.${silver_schema}.core_fiscal_calendar AS f ON f.date = d.date
  LEFT JOIN holiday_day AS h ON h.holiday_date = d.date
  LEFT JOIN lebaran AS l ON l.year = YEAR(d.date)
  LEFT JOIN lebaran AS l_ly ON l_ly.year = YEAR(d.date) - 1
  LEFT JOIN ramadan AS r ON r.year = YEAR(d.date)
),
calendar AS (
  SELECT
    *,
    IF(raw_offset BETWEEN -45 AND 21, raw_offset, NULL) AS lebaran_off
  FROM base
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
  ADD_MONTHS(CAST(DATE_TRUNC('MONTH', date) AS DATE), -12) AS month_ly,
  covered AS has_calendar_source,
  fiscal_year,
  fiscal_quarter,
  fiscal_month,
  fiscal_week,
  fiscal_week_year,
  fiscal_week_start,
  fiscal_week_end,
  days_in_fiscal_week,
  fiscal_year_weeks,
  is_53_week_year,
  period_454,
  quarter_454,
  period_454_start,
  period_454_end,
  week_of_period_454,
  comparable_date_ly,
  IF(covered, TRY_ELEMENT_AT(named, 1).name, NULL) AS holiday_name,
  IF(COALESCE(SIZE(named), 0) = 0, NULL, ARRAY_JOIN(TRANSFORM(named, x -> x.name), ' / ')) AS holiday_names,
  IF(COALESCE(SIZE(named), 0) = 0, NULL, TRANSFORM(named, x -> x.code)) AS holiday_codes,
  IF(covered, COALESCE(is_holiday, FALSE), NULL) AS is_holiday,
  IF(covered, COALESCE(is_store_closed, FALSE), NULL) AS is_store_closed,
  IF(covered, COALESCE(is_reduced_hours, FALSE), NULL) AS is_reduced_hours,
  IF(covered, COALESCE(in_ramadan, FALSE), NULL) AS is_ramadan,
  IF(covered, COALESCE(is_lebaran, FALSE), NULL) AS is_lebaran,
  IF(covered, COALESCE(is_cuti_bersama, FALSE), NULL) AS is_cuti_bersama,
  IF(covered, lebaran_off, NULL) AS lebaran_day_offset,
  IF(covered, DATE_ADD(lebaran_ly, lebaran_off), NULL) AS lebaran_aligned_date_ly,
  IF(covered, COALESCE(lebaran_off BETWEEN -14 AND -7, FALSE), NULL) AS is_thr_window,
  DAYOFMONTH(date) >= 25 OR DAYOFMONTH(date) <= 5 AS is_payday_window,
  DAYOFMONTH(date) BETWEEN 18 AND 24 AS is_tanggal_tua,
  IF(covered, COALESCE(is_shop_99 OR is_shop_1111 OR is_shop_1212, FALSE), NULL) AS is_harbolnas,
  IF(covered, CASE
    WHEN is_shop_99 THEN '9.9' WHEN is_shop_1111 THEN '11.11'
    WHEN is_shop_1212 THEN '12.12' END, NULL) AS harbolnas_event,
  IF(covered, COALESCE(is_school_holiday, FALSE), NULL) AS is_school_holiday,
  IF(covered, COALESCE(is_back_to_school, FALSE), NULL) AS is_back_to_school,
  IF(covered, CASE
    WHEN lebaran_off BETWEEN 0 AND 7 THEN 'LEBARAN'
    WHEN lebaran_off BETWEEN 8 AND 21 THEN 'POST_LEBARAN'
    WHEN in_ramadan THEN 'RAMADAN'
    WHEN is_shop_99 OR is_shop_1111 OR is_shop_1212 THEN 'HARBOLNAS'
    WHEN MONTH(date) = 12 THEN 'DECEMBER'
    ELSE 'NORMAL' END, NULL) AS season
FROM calendar
