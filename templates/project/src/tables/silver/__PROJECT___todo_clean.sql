-- TODO(new-project): clean the bronze rows (types, names, filters). SELECT only.
SELECT
  id,
  updated_at
FROM ${catalog}.${bronze_schema}.__PROJECT___todo_table
