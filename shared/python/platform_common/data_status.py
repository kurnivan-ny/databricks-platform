"""``<catalog>.ops.data_status``: one view with the freshness and run status of every project.

Replaces the freshness and status SQL that each dashboard used to carry. One row per
project and status item (long form, so a new item needs no new column)::

    project, sort_order, item, detail, refreshed_at

Items (``sort_order``): 1 last refresh, 2 refresh status, 3 last ingestion, 4 data quality.
A project is the prefix of its gold table names (``sales_store_daily`` -> ``sales``), and
its refresh time is the latest ``last_altered`` of those gold tables. Ingestion and data
quality come from ``ingestion_runs`` and ``dq_results`` (the latest run of the project).
Dashboards read it through ``platform_common.dashboards.data_status_datasets``.

It is created by the governance job, which CI runs after every deploy and which runs daily,
so a new catalog or a changed definition is picked up without a separate step.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from platform_common.identifiers import qualified_name
from platform_common.ops_log import DQ_RESULTS, RUNS

VIEW = "data_status"
LATE_AFTER_HOURS = 26  # the daily jobs run once a day; a little slack for slow runs


def view_sql(catalog: str, ops_schema: str = "ops", gold_schema: str = "gold") -> str:
    runs = qualified_name(catalog, ops_schema, RUNS)
    dq = qualified_name(catalog, ops_schema, DQ_RESULTS)
    tables = f"{qualified_name(catalog)}.information_schema.tables"
    return f"""CREATE OR REPLACE VIEW {qualified_name(catalog, ops_schema, VIEW)}
COMMENT 'Freshness, last ingestion and data quality per project; one row per project and item.'
AS
WITH refresh AS (
  SELECT split_part(table_name, '_', 1) AS project, MAX(last_altered) AS refreshed_at
  FROM {tables}
  WHERE table_schema = '{gold_schema}' AND table_type IN ('MANAGED', 'EXTERNAL')
  GROUP BY 1
),
last_run AS (
  SELECT project, run_id,
         ROW_NUMBER() OVER (PARTITION BY project ORDER BY MAX(finished_at) DESC) AS rn,
         MAX(finished_at) AS finished_at,
         COUNT(*) AS tables_loaded,
         SUM(CASE WHEN status = 'FAILED' THEN 1 ELSE 0 END) AS tables_failed
  FROM {runs}
  GROUP BY project, run_id
),
last_dq AS (
  SELECT project, COALESCE(job_run_id, run_id) AS run_key,
         ROW_NUMBER() OVER (PARTITION BY project ORDER BY MAX(checked_at) DESC) AS rn,
         MAX(checked_at) AS checked_at,
         COUNT(*) AS total,
         SUM(CASE WHEN status IN ('FAIL', 'ERROR') THEN 1 ELSE 0 END) AS failed,
         SUM(CASE WHEN status = 'WARN' THEN 1 ELSE 0 END) AS warned
  FROM {dq}
  GROUP BY project, COALESCE(job_run_id, run_id)
),
items AS (
  SELECT r.project, 1 AS sort_order, 'Last refresh (UTC)' AS item,
         date_format(r.refreshed_at, 'yyyy-MM-dd HH:mm') AS detail, r.refreshed_at
  FROM refresh r
  UNION ALL
  SELECT r.project, 2, 'Refresh status',
         CASE WHEN timestampdiff(HOUR, r.refreshed_at, current_timestamp()) <= {LATE_AFTER_HOURS}
              THEN 'On schedule'
              ELSE concat('Late: last refresh ',
                          CAST(timestampdiff(HOUR, r.refreshed_at, current_timestamp()) AS STRING),
                          ' h ago. Check the ', r.project, '_daily job.') END,
         r.refreshed_at
  FROM refresh r
  UNION ALL
  SELECT r.project, 3, 'Last ingestion',
         COALESCE(
           CASE WHEN l.tables_failed = 0
                THEN concat('Succeeded (', CAST(l.tables_loaded AS STRING), ' tables) at ',
                            date_format(l.finished_at, 'yyyy-MM-dd HH:mm'), ' UTC')
                ELSE concat('Failed: ', CAST(l.tables_failed AS STRING), ' of ',
                            CAST(l.tables_loaded AS STRING), ' tables at ',
                            date_format(l.finished_at, 'yyyy-MM-dd HH:mm'), ' UTC') END,
           'No ingestion run recorded'),
         r.refreshed_at
  FROM refresh r LEFT JOIN last_run l ON l.project = r.project AND l.rn = 1
  UNION ALL
  SELECT r.project, 4, 'Data quality',
         COALESCE(
           CASE WHEN q.failed = 0 AND q.warned = 0
                THEN concat('All ', CAST(q.total AS STRING), ' rules passed')
                ELSE concat(CAST(q.failed AS STRING), ' failed, ', CAST(q.warned AS STRING),
                            ' warnings of ', CAST(q.total AS STRING), ' rules') END,
           'No data quality run recorded'),
         r.refreshed_at
  FROM refresh r LEFT JOIN last_dq q ON q.project = r.project AND q.rn = 1
)
SELECT project, sort_order, item, detail, refreshed_at FROM items"""


def create_view(
    spark: Any,
    catalog: str,
    ops_schema: str = "ops",
    gold_schema: str = "gold",
    log: Callable[[str], None] = print,
) -> str:
    """Create the ops tables it reads if missing, then the view; returns its SQL."""
    from platform_common.ops_log import OpsLog

    OpsLog(spark, catalog, ops_schema).ensure_tables()
    statement = view_sql(catalog, ops_schema, gold_schema)
    spark.sql(statement)
    log(f"created view {qualified_name(catalog, ops_schema, VIEW)}")
    return statement
