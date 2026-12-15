-- One row per rafaksi claim, as it stands today (the claim moves SUBMITTED -> APPROVED or
-- REJECTED -> SETTLED; silver keeps the latest state). Price level: no store or region.
--   * month = the month the claim covers; submitted_month / settled_month place the money:
--     SUM(settled_amount) by settled_month is the rafaksi received per month (P&L, finance).
--   * approved_amount is 0 for a rejected claim; rejected_amount = claimed_amount for it.
--   * outstanding_amount = what the supplier still owes: the claim while it is under review,
--     the approved amount once approved, 0 when rejected or settled. short_paid_amount =
--     approved - settled on a settled claim (paid in part).
--   * days_to_settle = submission to settlement. days_open and ageing_bucket (0-30, 31-60 and
--     over 60 days since submission) are set for open claims only (SUBMITTED, APPROVED), as of
--     the latest data day.
WITH latest AS (
  SELECT MAX(business_date) AS latest_date
  FROM ${catalog}.${gold_schema}.fct_merchandising_sales_day
)
SELECT
  c.claim_id,
  c.supplier_id,
  c.claim_type,
  c.promo_id,
  c.product_id,
  c.price_valid_from,
  CAST(DATE_TRUNC('MONTH', c.period_start) AS DATE) AS month,
  c.period_start,
  c.period_end,
  c.submitted_date,
  CAST(DATE_TRUNC('MONTH', c.submitted_date) AS DATE) AS submitted_month,
  c.status,
  c.approved_date,
  c.settled_date,
  CAST(DATE_TRUNC('MONTH', c.settled_date) AS DATE) AS settled_month,
  c.settlement_method,
  c.reject_reason,
  c.status IN ('SUBMITTED', 'APPROVED') AS is_open,
  CAST(c.claimed_amount AS DECIMAL(18, 2)) AS claimed_amount,
  CAST(COALESCE(c.approved_amount, 0) AS DECIMAL(18, 2)) AS approved_amount,
  CAST(CASE WHEN c.status = 'REJECTED' THEN c.claimed_amount ELSE 0 END AS DECIMAL(18, 2)) AS rejected_amount,
  CAST(COALESCE(c.settled_amount, 0) AS DECIMAL(18, 2)) AS settled_amount,
  CAST(CASE WHEN c.status = 'SUBMITTED' THEN c.claimed_amount
            WHEN c.status = 'APPROVED' THEN c.approved_amount ELSE 0 END AS DECIMAL(18, 2)) AS outstanding_amount,
  CAST(CASE WHEN c.status = 'SETTLED' THEN c.approved_amount - COALESCE(c.settled_amount, 0) ELSE 0 END
       AS DECIMAL(18, 2)) AS short_paid_amount,
  CASE WHEN c.status = 'SETTLED' THEN datediff(c.settled_date, c.submitted_date) END AS days_to_settle,
  CASE WHEN c.status IN ('SUBMITTED', 'APPROVED') THEN datediff(l.latest_date, c.submitted_date) END AS days_open,
  CASE
    WHEN c.status NOT IN ('SUBMITTED', 'APPROVED') THEN NULL
    WHEN datediff(l.latest_date, c.submitted_date) <= 30 THEN '0-30 days'
    WHEN datediff(l.latest_date, c.submitted_date) <= 60 THEN '31-60 days'
    ELSE 'Over 60 days'
  END AS ageing_bucket,
  CAST(DATE_TRUNC('MONTH', c.period_start) AS DATE) = CAST(DATE_TRUNC('MONTH', l.latest_date) AS DATE) AS is_current_month
FROM ${catalog}.${silver_schema}.merchandising_supplier_claims AS c
CROSS JOIN latest AS l
