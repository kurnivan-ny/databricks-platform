-- Rafaksi per month, supplier and claim type (PROMO, MARKDOWN): the monthly roll-up of
-- fct_merchandising_rafaksi_item (definitions there), the grain of the KPI cards and trends.
-- Settled amounts are listed under the month the claim covers; the month the money arrived
-- (the P&L line "Rafaksi received") is settled_month in fct_merchandising_supplier_claim.
-- *_py (last year, same supplier and claim type, same month) are added by the table builder.
SELECT
  month,
  supplier_id,
  claim_type,
  CAST(SUM(entitlement_amount) AS DECIMAL(18, 2)) AS entitlement_amount,
  CAST(SUM(online_entitlement_amount) AS DECIMAL(18, 2)) AS online_entitlement_amount,
  CAST(SUM(adjustment_amount) AS DECIMAL(18, 2)) AS adjustment_amount,
  CAST(SUM(due_entitlement_amount) AS DECIMAL(18, 2)) AS due_entitlement_amount,
  CAST(SUM(claims) AS BIGINT) AS claims,
  CAST(SUM(claims_decided) AS BIGINT) AS claims_decided,
  CAST(SUM(claims_rejected) AS BIGINT) AS claims_rejected,
  CAST(SUM(claims_settled) AS BIGINT) AS claims_settled,
  CAST(SUM(claimed_amount) AS DECIMAL(18, 2)) AS claimed_amount,
  CAST(SUM(approved_amount) AS DECIMAL(18, 2)) AS approved_amount,
  CAST(SUM(rejected_amount) AS DECIMAL(18, 2)) AS rejected_amount,
  CAST(SUM(settled_amount) AS DECIMAL(18, 2)) AS settled_amount,
  CAST(SUM(unclaimed_amount) AS DECIMAL(18, 2)) AS unclaimed_amount,
  CAST(SUM(outstanding_amount) AS DECIMAL(18, 2)) AS outstanding_amount,
  CAST(SUM(short_paid_amount) AS DECIMAL(18, 2)) AS short_paid_amount,
  CAST(SUM(days_to_settle_total) AS BIGINT) AS days_to_settle_total,
  is_current_month
FROM ${catalog}.${gold_schema}.fct_merchandising_rafaksi_item
GROUP BY month, supplier_id, claim_type, is_current_month
