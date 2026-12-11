-- Distribution centre dimension for every domain (core owns it). Master data is current
-- state only: no history.
SELECT
  dc_id,
  dc_name,
  city,
  regions,
  capacity_units_day
FROM ${catalog}.${silver_schema}.core_dcs
