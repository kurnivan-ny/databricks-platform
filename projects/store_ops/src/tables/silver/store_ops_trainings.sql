-- One row per completed training course of an employee.
SELECT
  training_id,
  employee_id,
  course,
  CAST(completed_at AS DATE) AS completed_at
FROM ${catalog}.${bronze_schema}.store_ops_trainings
