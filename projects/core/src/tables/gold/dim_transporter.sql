-- Transport company dimension for every domain (core owns it). Current state only.
SELECT
  transporter_id,
  transporter_name,
  cities
FROM ${catalog}.${silver_schema}.core_transporters
