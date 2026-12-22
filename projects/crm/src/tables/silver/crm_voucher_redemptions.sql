-- One row per redeemed voucher: the SALE receipt it was used on, the channel and store of that
-- receipt and the amount, which is already inside the receipt's line discounts.
SELECT
  voucher_id,
  txn_id,
  CAST(business_date AS DATE) AS business_date,
  redeemed_at,
  redemption_channel,
  store_id,
  CAST(discount_amount AS DECIMAL(12, 2)) AS discount_amount
FROM ${catalog}.${bronze_schema}.crm_voucher_redemptions
