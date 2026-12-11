-- One row per employee (store and DC staff). Personal data (full_name, email, phone) stays in
-- bronze and is not selected here; the hourly rate is confidential (ABAC tag in tables.yml).
-- A leaver keeps the row: left_at is the last day of employment.
SELECT
  employee_id,
  location_id,
  role,
  contract,
  CAST(hourly_rate AS DECIMAL(8, 2)) AS hourly_rate,
  CAST(hired_at AS DATE) AS hired_at,
  CAST(left_at AS DATE) AS left_at
FROM ${catalog}.${bronze_schema}.store_ops_employees
