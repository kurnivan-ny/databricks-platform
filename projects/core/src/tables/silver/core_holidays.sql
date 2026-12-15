-- One row per date and holiday (a date can carry several), straight from the source calendar.
SELECT
  CAST(holiday_date AS DATE) AS holiday_date,
  holiday_code,
  holiday_name,
  holiday_type,
  is_store_closed,
  reduced_hours
FROM ${catalog}.${bronze_schema}.core_mdm_holidays
