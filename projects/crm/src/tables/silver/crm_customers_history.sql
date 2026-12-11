-- Member history as SCD Type 2 (write: scd2): one row per member version. A change of home
-- store, city, tier, marketing consent or the soft-delete flag opens a new version, valid
-- from the source updated_at. History starts at the first build.
SELECT
  customer_id,
  home_store_id,
  city,
  tier,
  joined_at,
  consent_marketing,
  is_deleted,
  erased_date,
  updated_at
FROM ${catalog}.${silver_schema}.crm_customers
