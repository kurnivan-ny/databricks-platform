"""``<catalog>.semantic.data_status``: one view with the freshness and run status of every project.

Replaces the freshness and status SQL that each dashboard used to carry. One row per
project and status item (long form, so a new item needs no new column)::

    project, sort_order, item, detail, refreshed_at

Items (``sort_order``): 1 last refresh, 2 refresh status, 3 last ingestion, 4 data quality.
A project is one that has written to ``ingestion_runs`` or ``dq_results``; its gold tables
are ``fct_<project>_*``, ``agg_<project>_*`` or the older ``<project>_*`` (``dim_*`` belong
to ``core``), and its refresh time is the latest ``last_altered`` of those tables.
Ingestion and data quality come from ``ingestion_runs`` and ``dq_results`` (the latest
run of the project).
Dashboards read it through ``platform_common.dashboards.data_status_datasets``.

Every project's publish-metric-views step and the governance job (re)create it.
It lives in the semantic schema (the only one business users read) and runs with its
owner's rights, so dashboard viewers need no access to ops or gold. It is created by the
governance job, which CI runs after every deploy and which runs daily,
so a new catalog or a changed definition is picked up without a separate step.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from platform_common.identifiers import qualified_name
from platform_common.ops_log import DQ_RESULTS, RUNS

VIEW = "data_status"
LATE_AFTER_HOURS = 26  # the daily jobs run once a day; a little slack for slow runs
# Projects whose job is not daily are late after longer (the weekly forecast: 8 days).
LATE_AFTER_HOURS_BY_PROJECT = {"forecasting": 192}


def view_sql(
    catalog: str,
    ops_schema: str = "ops",
    gold_schema: str = "gold",
    view_schema: str = "semantic",
) -> str:
    runs = qualified_name(catalog, ops_schema, RUNS)
    dq = qualified_name(catalog, ops_schema, DQ_RESULTS)
    tables = f"{qualified_name(catalog)}.information_schema.tables"
    job_suffix = (
        "CASE r.project "
        + "".join(f"WHEN '{p}' THEN '_weekly' " for p in LATE_AFTER_HOURS_BY_PROJECT)
        + "ELSE '_daily' END"
    )
    late_after = (
        "CASE r.project "
        + "".join(f"WHEN '{p}' THEN {h} " for p, h in LATE_AFTER_HOURS_BY_PROJECT.items())
        + f"ELSE {LATE_AFTER_HOURS} END"
    )
    return f"""CREATE OR REPLACE VIEW {qualified_name(catalog, view_schema, VIEW)}
COMMENT 'Freshness, last ingestion and data quality per project; one row per project and item.'
AS
WITH projects AS (
  SELECT DISTINCT project FROM {runs}
  UNION
  SELECT DISTINCT project FROM {dq}
),
refresh AS (
  SELECT p.project, MAX(t.last_altered) AS refreshed_at
  FROM {tables} t
  JOIN projects p
    ON t.table_name RLIKE concat('^(fct_|agg_)?', p.project, '_')
    OR (p.project = 'core' AND t.table_name RLIKE '^dim_')
  WHERE t.table_schema = '{gold_schema}' AND t.table_type IN ('MANAGED', 'EXTERNAL')
  GROUP BY p.project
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
         CASE WHEN timestampdiff(HOUR, r.refreshed_at, current_timestamp())
                   <= {late_after}
              THEN 'On schedule'
              ELSE concat('Late: last refresh ',
                          CAST(timestampdiff(HOUR, r.refreshed_at, current_timestamp()) AS STRING),
                          ' h ago. Check the ', r.project, {job_suffix}, ' job.') END,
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
    view_schema: str = "semantic",
    log: Callable[[str], None] = print,
) -> str:
    """Create the ops tables it reads if missing, then the view; returns its SQL.
    Drops the phase 2.1 copy in the ops schema (admin-only, so viewers could not read it)."""
    from platform_common.ops_log import OpsLog

    OpsLog(spark, catalog, ops_schema).ensure_tables()
    spark.sql(f"CREATE SCHEMA IF NOT EXISTS {qualified_name(catalog, view_schema)}")
    statement = view_sql(catalog, ops_schema, gold_schema, view_schema)
    spark.sql(statement)
    spark.sql(f"DROP VIEW IF EXISTS {qualified_name(catalog, ops_schema, VIEW)}")
    log(f"created view {qualified_name(catalog, view_schema, VIEW)}")
    return statement
