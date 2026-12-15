-- Supplier support share per claim type (PROMO or MARKDOWN) and validity period. The MARKDOWN
-- share is published once a year; PROMO funding lives on the promotion itself (funding_pct).
SELECT
  supplier_id,
  claim_type,
  CAST(support_pct AS DECIMAL(5, 2)) AS support_pct,
  CAST(valid_from AS DATE) AS valid_from,
  CAST(valid_to AS DATE) AS valid_to,
  updated_at
FROM ${catalog}.${bronze_schema}.merchandising_rafaksi_terms
