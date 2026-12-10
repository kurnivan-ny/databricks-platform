"""Operational log of the platform: ingestion runs, watermarks, schema changes, data quality.

Delta tables in ``<catalog>.<ops schema>`` (default ``ops``), shared by every project and
read by the Platform Ops dashboard:

  ingestion_runs         one row per table per ingestion run (status, row counts, timings)
  ingestion_watermarks   last loaded watermark per source and target table (upserted)
  ingestion_sources      how each source table loads: load type, keys, watermark column
  schema_changes         columns added / removed / retyped in a source, as detected
  dq_results             one row per data-quality rule per table per run (platform_common.dq)
  dq_failures            sample failing rows per rule per run (as JSON)
  dashboards             deployed dashboards (id -> name), written after each deploy by
                         scripts/register_dashboards.py (for the usage page)

All values reach SQL through :func:`sql_literal`, so error messages and names cannot break
or inject into the statements.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import astuple, dataclass, fields, replace
from datetime import date, datetime
from typing import Any

from platform_common.identifiers import qualified_name

RUNS = "ingestion_runs"
WATERMARKS = "ingestion_watermarks"
SCHEMA_CHANGES = "schema_changes"
SOURCES = "ingestion_sources"
DQ_RESULTS = "dq_results"
DQ_FAILURES = "dq_failures"
DASHBOARDS = "dashboards"
MAX_ERROR_LENGTH = 4000


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    job_run_id: str | None
    project: str
    source_system: str
    source_table: str
    target_table: str
    load_type: str
    status: str  # SUCCESS | FAILED
    rows_read: int | None
    rows_inserted: int | None
    rows_updated: int | None
    watermark_column: str | None
    watermark_from: str | None
    watermark_to: str | None
    started_at: datetime
    finished_at: datetime
    duration_seconds: float
    error_message: str | None = None


@dataclass(frozen=True)
class SchemaChange:
    run_id: str
    source_system: str
    source_table: str
    target_table: str
    change_type: str  # ADDED | REMOVED | TYPE_CHANGED
    column_name: str
    old_type: str | None
    new_type: str | None
    action: str
    detected_at: datetime


@dataclass(frozen=True)
class DQRuleResult:
    run_id: str
    job_run_id: str | None
    project: str
    layer: str
    table_name: str
    rule: str
    function: str
    criticality: str  # error | warn
    columns: str | None
    rows_checked: int | None
    rows_failed: int | None
    status: str  # PASS | WARN | FAIL | ERROR (the check itself could not run)
    dimension: str | None  # completeness | uniqueness | validity | ... (platform_common.dq)
    description: str | None
    definition: str | None
    checked_at: datetime
    error_message: str | None = None


_SQL_TYPES = {
    "str": "STRING",
    "str | None": "STRING",
    "int | None": "BIGINT",
    "float": "DOUBLE",
    "datetime": "TIMESTAMP",
}

TABLE_COMMENTS = {
    RUNS: "One row per table per ingestion run: status, rows read/inserted/updated, "
    "watermark range and timing.",
    WATERMARKS: "Last loaded watermark per source table; the next incremental load reads "
    "rows after it.",
    SCHEMA_CHANGES: "Source schema drift detected by the ingestion framework and what was "
    "done about it.",
    SOURCES: "How each source table is loaded (load type, merge keys, watermark column), "
    "as configured in the latest ingestion run.",
    DQ_RESULTS: "One row per data-quality rule per table per run: rows checked, rows "
    "failed and status (PASS / WARN / FAIL / ERROR).",
    DQ_FAILURES: "Sample rows that failed a data-quality rule, per rule per run, as JSON.",
    DASHBOARDS: "Dashboards deployed by the bundles (id and name), refreshed after every "
    "deploy; joins dashboard usage from system.access.audit to names.",
}


def _ddl(record_type: type) -> str:
    return ", ".join(f"{f.name} {_SQL_TYPES[f.type]}" for f in fields(record_type))


TABLE_DDL = {
    RUNS: _ddl(RunRecord),
    SCHEMA_CHANGES: _ddl(SchemaChange),
    SOURCES: (
        "source_system STRING, source_table STRING, target_table STRING, load_type STRING, "
        "merge_keys STRING, watermark_column STRING, watermark_lag_minutes INT, "
        "on_schema_change STRING, comment STRING, updated_at TIMESTAMP"
    ),
    DQ_RESULTS: _ddl(DQRuleResult),
    DQ_FAILURES: (
        "run_id STRING, project STRING, layer STRING, table_name STRING, rule STRING, "
        "criticality STRING, message STRING, row_json STRING, checked_at TIMESTAMP"
    ),
    WATERMARKS: (
        "source_system STRING, source_table STRING, target_table STRING, "
        "watermark_column STRING, watermark_value STRING, run_id STRING, updated_at TIMESTAMP"
    ),
    DASHBOARDS: (
        "dashboard_id STRING, display_name STRING, project STRING, resource_key STRING, "
        "updated_at TIMESTAMP"
    ),
}


def sql_literal(value: Any) -> str:
    """Render a Python value as a Spark SQL literal."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, datetime):
        return f"TIMESTAMP'{value.strftime('%Y-%m-%d %H:%M:%S.%f')}'"
    if isinstance(value, date):
        return f"DATE'{value.isoformat()}'"
    text = str(value).replace("\\", "\\\\").replace("'", "\\'")
    return f"'{text}'"


def _values_row(record: Any) -> str:
    return "(" + ", ".join(sql_literal(v) for v in astuple(record)) + ")"


class OpsLog:
    """Reads and writes the ops tables through a SparkSession (or anything with ``.sql``)."""

    def __init__(self, spark: Any, catalog: str, schema: str):
        self.spark = spark
        self.catalog, self.schema = catalog, schema

    def table(self, name: str) -> str:
        return qualified_name(self.catalog, self.schema, name)

    def ensure_tables(self) -> None:
        self.spark.sql(
            f"CREATE SCHEMA IF NOT EXISTS {qualified_name(self.catalog, self.schema)} "
            "COMMENT 'Platform operations: ingestion runs, watermarks, schema changes.'"
        )
        for name, ddl in TABLE_DDL.items():
            self.spark.sql(
                f"CREATE TABLE IF NOT EXISTS {self.table(name)} ({ddl}) "
                f"COMMENT {sql_literal(TABLE_COMMENTS[name])}"
            )

    # ------------------------------------------------------------------ watermarks

    def get_watermark(self, source_system: str, source_table: str, target_table: str) -> str | None:
        """Watermarks are per source *and* target: two projects (or a table moving to another
        project, like stores/products from sales to core) can load the same source table."""
        rows = self.spark.sql(
            f"SELECT watermark_value FROM {self.table(WATERMARKS)} "
            f"WHERE source_system = {sql_literal(source_system)} "
            f"AND source_table = {sql_literal(source_table)} "
            f"AND target_table = {sql_literal(target_table)}"
        ).collect()
        return str(rows[0][0]) if rows and rows[0][0] is not None else None

    def set_watermark(
        self,
        source_system: str,
        source_table: str,
        target_table: str,
        column: str,
        value: str,
        run_id: str,
    ) -> None:
        source = (
            f"SELECT {sql_literal(source_system)} AS source_system, "
            f"{sql_literal(source_table)} AS source_table, "
            f"{sql_literal(target_table)} AS target_table, "
            f"{sql_literal(column)} AS watermark_column, {sql_literal(value)} AS watermark_value, "
            f"{sql_literal(run_id)} AS run_id, current_timestamp() AS updated_at"
        )
        self.spark.sql(
            f"MERGE INTO {self.table(WATERMARKS)} AS t USING ({source}) AS s "
            "ON t.source_system = s.source_system AND t.source_table = s.source_table "
            "AND t.target_table = s.target_table "
            "WHEN MATCHED THEN UPDATE SET * WHEN NOT MATCHED THEN INSERT *"
        )

    def register_sources(self, rows: Sequence[dict[str, Any]]) -> None:
        """Upsert how each source table loads (one row per source table)."""
        if not rows:
            return
        columns = (
            "source_system",
            "source_table",
            "target_table",
            "load_type",
            "merge_keys",
            "watermark_column",
            "watermark_lag_minutes",
            "on_schema_change",
            "comment",
        )
        selects = " UNION ALL ".join(
            "SELECT "
            + ", ".join(f"{sql_literal(row.get(c))} AS {c}" for c in columns)
            + ", current_timestamp() AS updated_at"
            for row in rows
        )
        self.spark.sql(
            f"MERGE INTO {self.table(SOURCES)} AS t USING ({selects}) AS s "
            "ON t.source_system = s.source_system AND t.source_table = s.source_table "
            "AND t.target_table = s.target_table "
            "WHEN MATCHED THEN UPDATE SET * WHEN NOT MATCHED THEN INSERT *"
        )

    # ------------------------------------------------------------------ append-only logs

    def _insert(self, name: str, record_type: type, records: Sequence[Any]) -> None:
        if not records:
            return
        columns = ", ".join(f.name for f in fields(record_type))
        rows = ", ".join(_values_row(r) for r in records)
        self.spark.sql(f"INSERT INTO {self.table(name)} ({columns}) VALUES {rows}")

    def record_run(self, record: RunRecord) -> None:
        if record.error_message and len(record.error_message) > MAX_ERROR_LENGTH:
            record = replace(record, error_message=record.error_message[:MAX_ERROR_LENGTH])
        self._insert(RUNS, RunRecord, [record])

    def record_schema_changes(self, changes: Iterable[SchemaChange]) -> None:
        self._insert(SCHEMA_CHANGES, SchemaChange, list(changes))

    def record_dq_results(self, results: Iterable[DQRuleResult]) -> None:
        trimmed = [
            replace(r, error_message=r.error_message[:MAX_ERROR_LENGTH])
            if r.error_message and len(r.error_message) > MAX_ERROR_LENGTH
            else r
            for r in results
        ]
        self._insert(DQ_RESULTS, DQRuleResult, trimmed)
