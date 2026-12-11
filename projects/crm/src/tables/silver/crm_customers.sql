-- One row per member (bronze merges changed rows of crm.customers).
-- Personal data (full_name, email, phone, birth_date) stays in bronze: nothing downstream
-- needs it, so silver keeps only the pseudonymous attributes.
-- Soft-deleted members (right to erasure) stay: their sales and points history still
-- belongs to them; is_deleted / erased_date flag them.
SELECT
  customer_id,
  home_store_id,
  city,
  tier,
  CAST(joined_at AS DATE) AS joined_at,
  consent_marketing,
  COALESCE(is_deleted, FALSE) AS is_deleted,
  CAST(deleted_at AS DATE) AS erased_date,
  updated_at
FROM ${catalog}.${bronze_schema}.crm_customers
