-- One row per transport company; cities (the cities it serves) is flattened to text because
-- the source column is an array.
SELECT
  transporter_id,
  transporter_name,
  concat_ws(', ', cities) AS cities
FROM ${catalog}.${bronze_schema}.core_mdm_transporters
