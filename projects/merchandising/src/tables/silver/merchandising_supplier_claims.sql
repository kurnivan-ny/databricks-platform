-- One row per rafaksi claim (a mutable row: SUBMITTED, then APPROVED or REJECTED, then SETTLED).
-- PROMO claims carry promo_id; MARKDOWN claims carry product_id (and the start of the markdown).
-- The period is the month the claim covers. approved_* fill in on the decision (a REJECTED claim
-- has approved_amount 0 and a reject_reason), settled_* and settlement_method when it is paid
-- (INVOICE_DEDUCTION or CREDIT_NOTE).
SELECT
  claim_id,
  supplier_id,
  claim_type,
  promo_id,
  product_id,
  CAST(price_valid_from AS DATE) AS price_valid_from,
  CAST(period_start AS DATE) AS period_start,
  CAST(period_end AS DATE) AS period_end,
  CAST(claimed_amount AS DECIMAL(14, 2)) AS claimed_amount,
  CAST(submitted_date AS DATE) AS submitted_date,
  status,
  CAST(approved_amount AS DECIMAL(14, 2)) AS approved_amount,
  CAST(approved_date AS DATE) AS approved_date,
  CAST(settled_amount AS DECIMAL(14, 2)) AS settled_amount,
  CAST(settled_date AS DATE) AS settled_date,
  settlement_method,
  reject_reason,
  updated_at
FROM ${catalog}.${bronze_schema}.merchandising_supplier_claims
