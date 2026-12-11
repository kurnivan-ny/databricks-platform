-- One row per contacted member of a campaign, written when the 7-day response window has
-- closed: opened = the message was opened, converted_txn_id = the first receipt of the
-- member inside the window (NULL = no purchase).
SELECT
  campaign_id,
  customer_id,
  opened,
  converted_txn_id
FROM ${catalog}.${bronze_schema}.crm_campaign_responses
