-- One row per campaign (EMAIL or SMS to a member segment) with its total cost.
SELECT
  campaign_id,
  name AS campaign_name,
  channel,
  segment,
  CAST(sent_at AS TIMESTAMP) AS sent_at,
  CAST(sent_at AS DATE) AS sent_date,
  CAST(cost AS DECIMAL(12, 2)) AS cost
FROM ${catalog}.${bronze_schema}.crm_campaigns
