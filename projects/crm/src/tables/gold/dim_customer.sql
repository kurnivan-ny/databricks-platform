-- Customer (member) dimension (SCD Type 2): one row per member version, pseudonymous.
-- No name, e-mail, phone or birth date: dashboards and facts only ever see customer_id and
-- segment attributes. Join is_current for current attributes.
-- region is the home store's region (ABAC row filter); a member without a home store in
-- dim_store has none and is hidden from region-restricted users.
SELECT
  h.customer_id,
  h.home_store_id,
  s.region,
  h.city,
  h.tier,
  h.joined_at,
  CAST(DATE_TRUNC('MONTH', h.joined_at) AS DATE) AS joined_month,
  h.consent_marketing,
  h.is_deleted,
  h.erased_date,
  h.valid_from,
  h.valid_to,
  h.is_current
FROM ${catalog}.${silver_schema}.crm_customers_history AS h
LEFT JOIN ${catalog}.${gold_schema}.dim_store AS s
  ON s.store_id = h.home_store_id AND s.is_current
