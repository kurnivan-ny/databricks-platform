-- One row per voucher issued to a member (online campaign or store checkout). status moves
-- ACTIVE -> REDEEMED or EXPIRED; the redemption itself is in crm_voucher_redemptions.
SELECT
  voucher_id,
  customer_id,
  campaign_id,
  issuing_channel,
  issuing_store_id,
  voucher_type,
  CAST(discount_value AS DECIMAL(12, 2)) AS discount_value,
  CAST(max_discount AS DECIMAL(12, 2)) AS max_discount,
  CAST(min_spend AS DECIMAL(12, 2)) AS min_spend,
  CAST(issue_date AS DATE) AS issue_date,
  issued_at,
  CAST(expiry_date AS DATE) AS expiry_date,
  status
FROM ${catalog}.${bronze_schema}.crm_vouchers
