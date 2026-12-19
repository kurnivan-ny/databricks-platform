"""Config-driven JDBC ingestion: copy source tables into bronze Delta tables.

A project lists its source tables in a YAML file such as
``projects/sales/src/ingestion/sources.yml``::

    source:
      system: neon_pos              # label in the ops tables and the _source column
      schema: pos                   # schema in the source database
      watermark_lag_minutes: 10     # only read rows older than this (see below)
      fetch_size: 10000
      on_schema_change: add_columns # or: fail
    target:
      catalog: catalog              # value keys, as in tables.yml
      schema: bronze_schema
      ops_schema: ops_schema
    tables:
      - source: transactions
        target: sales_pos_transactions
        load: append
        keys: [txn_id]
        watermark: created_at

Load types
  append     insert-only source: read rows with ``watermark`` > last watermark and insert
             them; with ``keys``, rows already in the target are skipped (a re-run after a
             failure never duplicates).
  update     mutable source: read rows changed since the last watermark (``updated_at``)
             and MERGE them on ``keys``. Soft deletes arrive as ordinary updates.
  overwrite  small snapshot: read the whole table and replace the target.

Every bronze row gets audit columns: ``_ingested_at``, ``_run_id`` and ``_source``.

Watermarks are timestamps, stored as text in ``ops.ingestion_watermarks`` and advanced
to the largest value actually loaded, only after the target write succeeded. A source
transaction stamps rows with its *start* time but they become visible at commit, so rows
newer than ``watermark_lag_minutes`` are left for the next run instead of being skipped
forever. Each table is read from the source once into a staging table in the ops schema;
counts, the new watermark and the write all come from that staging copy.

Schema drift (source vs existing target) is logged in ``ops.schema_changes``. New
columns are added to the target (``on_schema_change: add_columns``) or fail the table
(``fail``); a removed column is kept and left NULL for new rows; a changed type fails
the table. ``overwrite`` tables simply take the new schema.

One failing table does not stop the others; the run raises at the end if any failed.
"""

from __future__ import annotations

import re
import time
import traceback
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from platform_common.identifiers import qualified_name, validate_identifier
from platform_common.ops_log import OpsLog, RunRecord, SchemaChange, sql_literal

LOAD_TYPES = frozenset({"append", "update", "overwrite"})
SCHEMA_CHANGE_POLICIES = frozenset({"add_columns", "fail"})
STAGE_PREFIX = "_ingest_stage_"
WATERMARK_FORMAT = "yyyy-MM-dd HH:mm:ss.SSSSSS"  # Spark pattern, session time zone UTC
_WATERMARK = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(\.\d{1,6})?")

Reader = Callable[[str], Any]  # SQL query (source dialect) -> DataFrame


@dataclass(frozen=True)
class SourceTable:
    source: str
    target: str
    load: str
    keys: tuple[str, ...] = ()
    watermark: str | None = None
    comment: str = ""
    schema: str | None = None  # source schema of this table; default: source.schema


@dataclass(frozen=True)
class SourceConfig:
    system: str
    schema: str
    tables: tuple[SourceTable, ...]
    catalog_key: str = "catalog"
    target_schema_key: str = "bronze_schema"
    ops_schema_key: str = "ops_schema"
    watermark_lag_minutes: int = 10
    fetch_size: int = 10000
    on_schema_change: str = "add_columns"

    @property
    def value_keys(self) -> list[str]:
        return [self.catalog_key, self.target_schema_key, self.ops_schema_key]


@dataclass(frozen=True)
class IngestResult:
    source_table: str
    target_table: str
    load: str
    status: str
    rows_read: int | None = None
    rows_inserted: int | None = None
    rows_updated: int | None = None
    watermark_from: str | None = None
    watermark_to: str | None = None
    schema_changes: tuple[SchemaChange, ...] = ()
    error: str | None = None


class SchemaDriftError(RuntimeError):
    """The source schema changed in a way the target cannot absorb automatically."""


class IngestionFailed(RuntimeError):
    """At least one table failed; the others were still loaded."""


@dataclass
class RunContext:
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    job_run_id: str | None = None
    project: str = ""
    full_refresh: bool = False


# --------------------------------------------------------------------------- config


def parse_sources(data: Mapping[str, Any]) -> SourceConfig:
    source = dict(data.get("source") or {})
    target = dict(data.get("target") or {})
    known = set(SourceTable.__dataclass_fields__)
    tables = []
    for raw in data.get("tables") or []:
        unknown = set(raw) - known
        if unknown:
            raise ValueError(f"table {raw.get('source')!r}: unknown keys {sorted(unknown)}")
        values = dict(raw)
        values["keys"] = tuple(values.get("keys") or ())
        tables.append(SourceTable(**values))
    optional = {
        k: source[k]
        for k in ("watermark_lag_minutes", "fetch_size", "on_schema_change")
        if k in source
    }
    return SourceConfig(
        system=source.get("system", ""),
        schema=source.get("schema", ""),
        tables=tuple(tables),
        catalog_key=target.get("catalog", "catalog"),
        target_schema_key=target.get("schema", "bronze_schema"),
        ops_schema_key=target.get("ops_schema", "ops_schema"),
        **optional,
    )


def load_sources(path: str | Path) -> SourceConfig:
    import yaml

    with Path(path).open(encoding="utf-8") as handle:
        return parse_sources(yaml.safe_load(handle) or {})


def _check(label: str, value: Any, problems: list[str]) -> None:
    try:
        validate_identifier(value)
    except ValueError as exc:
        problems.append(f"{label}: {exc}")


def validate_sources(config: SourceConfig) -> list[str]:
    """Problems with the config (empty when valid); checked in unit tests and at run time."""
    problems: list[str] = []
    _check("source.system", config.system, problems)
    _check("source.schema", config.schema, problems)
    if not isinstance(config.watermark_lag_minutes, int) or config.watermark_lag_minutes < 0:
        problems.append("source.watermark_lag_minutes must be a non-negative integer")
    if not isinstance(config.fetch_size, int) or config.fetch_size <= 0:
        problems.append("source.fetch_size must be a positive integer")
    if config.on_schema_change not in SCHEMA_CHANGE_POLICIES:
        problems.append(f"source.on_schema_change must be one of {sorted(SCHEMA_CHANGE_POLICIES)}")
    if not config.tables:
        problems.append("no tables configured")
    sources: set[str] = set()
    targets: set[str] = set()
    for spec in config.tables:
        label = f"table {spec.source!r}"
        _check(label, spec.source, problems)
        _check(f"{label} target", spec.target, problems)
        if spec.schema is not None:
            _check(f"{label} schema", spec.schema, problems)
        if spec.source in sources:
            problems.append(f"{label}: listed twice")
        if spec.target in targets:
            problems.append(f"{label}: target {spec.target!r} used twice")
        sources.add(spec.source)
        targets.add(spec.target)
        if spec.load not in LOAD_TYPES:
            problems.append(f"{label}: unknown load {spec.load!r} (use {sorted(LOAD_TYPES)})")
        for key in spec.keys:
            _check(f"{label} key", key, problems)
        if spec.watermark is not None:
            _check(f"{label} watermark", spec.watermark, problems)
        if spec.load in ("append", "update") and not spec.watermark:
            problems.append(f"{label}: {spec.load} needs a 'watermark' column")
        if spec.load == "update" and not spec.keys:
            problems.append(f"{label}: update needs 'keys' to merge on")
        if spec.load == "overwrite" and spec.watermark:
            problems.append(f"{label}: overwrite reads the whole table; drop 'watermark'")
        if "'" in spec.comment or "\\" in spec.comment:
            problems.append(f"{label}: comment must not contain quotes or backslashes")
    return problems


# --------------------------------------------------------------------------- SQL text


def jdbc_url(scheme: str, host: str, database: str, params: Mapping[str, Any]) -> str:
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return f"jdbc:{scheme}://{host}/{database}" + (f"?{query}" if query else "")


def check_watermark(value: str) -> str:
    if not _WATERMARK.fullmatch(value):
        raise ValueError(f"invalid watermark {value!r}: expected 'YYYY-MM-DD HH:MM:SS[.ffffff]'")
    return value


def source_query(config: SourceConfig, spec: SourceTable, watermark: str | None) -> str:
    """The query sent to the source (PostgreSQL dialect). Watermarks are UTC."""
    schema = validate_identifier(spec.schema or config.schema)
    table = f"{schema}.{validate_identifier(spec.source)}"
    if spec.load == "overwrite" or not spec.watermark:
        return f"SELECT * FROM {table}"
    column = validate_identifier(spec.watermark)
    conditions = []
    if watermark:
        conditions.append(f"{column} > TIMESTAMPTZ '{check_watermark(watermark)}+00'")
    conditions.append(
        f"{column} <= now() - make_interval(mins => {int(config.watermark_lag_minutes)})"
    )
    return f"SELECT * FROM {table} WHERE " + " AND ".join(conditions)


def detect_schema_changes(
    source: Iterable[tuple[str, str]], target: Iterable[tuple[str, str]]
) -> list[tuple[str, str, str | None, str | None]]:
    """(change_type, column, old_type, new_type) for source vs target columns."""
    src = {name.lower(): (name, kind) for name, kind in source}
    tgt = {name.lower(): (name, kind) for name, kind in target}
    changes: list[tuple[str, str, str | None, str | None]] = []
    for key, (name, kind) in src.items():
        if key not in tgt:
            changes.append(("ADDED", name, None, kind))
        elif tgt[key][1].lower() != kind.lower():
            changes.append(("TYPE_CHANGED", name, tgt[key][1], kind))
    for key, (name, kind) in tgt.items():
        if key not in src:
            changes.append(("REMOVED", name, kind, None))
    return changes


def merge_sql(
    target: str, stage: str, columns: Iterable[str], keys: Iterable[str], update: bool
) -> str:
    """MERGE with explicit column lists (target-only columns are left untouched)."""
    cols = list(columns)
    keys = list(keys)
    condition = " AND ".join(f"t.`{k}` <=> s.`{k}`" for k in keys)
    statement = f"MERGE INTO {target} AS t USING {stage} AS s ON {condition}"
    if update:
        assignments = ", ".join(f"t.`{c}` = s.`{c}`" for c in cols if c not in keys)
        statement += f" WHEN MATCHED THEN UPDATE SET {assignments}"
    names = ", ".join(f"`{c}`" for c in cols)
    values = ", ".join(f"s.`{c}`" for c in cols)
    return statement + f" WHEN NOT MATCHED THEN INSERT ({names}) VALUES ({values})"


# --------------------------------------------------------------------------- execution


def jdbc_reader(spark: Any, url: str, user: str, password: str, fetch_size: int) -> Reader:
    """A reader that runs one query against the source over JDBC."""

    def read(query: str) -> Any:
        return (
            spark.read.format("jdbc")
            .option("url", url)
            .option("user", user)
            .option("password", password)
            .option("fetchsize", str(fetch_size))
            .option("query", query)
            .load()
        )

    return read


def _scalar(spark: Any, sql: str) -> Any:
    return spark.sql(sql).collect()[0][0]


def _merge_counts(rows: list[Any]) -> tuple[int | None, int | None]:
    if not rows or not hasattr(rows[0], "asDict"):
        return None, None
    metrics = rows[0].asDict()
    return metrics.get("num_inserted_rows"), metrics.get("num_updated_rows")


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def ingest_table(
    spark: Any,
    config: SourceConfig,
    spec: SourceTable,
    values: Mapping[str, str],
    read: Reader,
    ops: OpsLog,
    ctx: RunContext,
    log: Callable[[str], None] = print,
) -> IngestResult:
    catalog = values[config.catalog_key]
    target = qualified_name(catalog, values[config.target_schema_key], spec.target)
    stage = ops.table(STAGE_PREFIX + spec.target)
    started, clock = _now(), time.monotonic()
    incremental = spec.load != "overwrite"
    watermark_from = None
    changes: list[SchemaChange] = []
    rows_read = inserted = updated = None
    watermark_to = None

    def change(kind: str, column: str, old: str | None, new: str | None, action: str) -> None:
        changes.append(
            SchemaChange(
                ctx.run_id,
                config.system,
                spec.source,
                target,
                kind,
                column,
                old,
                new,
                action,
                _now(),
            )
        )

    try:
        if incremental and not ctx.full_refresh:
            watermark_from = ops.get_watermark(config.system, spec.source, target)
        query = source_query(config, spec, watermark_from)
        source_label = f"{config.system}:{spec.schema or config.schema}.{spec.source}"
        frame = read(query).selectExpr(
            "*",
            "current_timestamp() AS _ingested_at",
            f"{sql_literal(ctx.run_id)} AS _run_id",
            f"{sql_literal(source_label)} AS _source",
        )
        frame.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(
            stage.replace("`", "")
        )
        rows_read = int(_scalar(spark, f"SELECT COUNT(*) FROM {stage}"))
        stage_columns = list(spark.table(stage.replace("`", "")).dtypes)
        exists = spark.catalog.tableExists(target.replace("`", ""))

        replace = not exists or spec.load == "overwrite" or ctx.full_refresh
        if exists and not replace:
            target_columns = list(spark.table(target.replace("`", "")).dtypes)
            drift = detect_schema_changes(stage_columns, target_columns)
            blocking = [c for c in drift if c[0] == "TYPE_CHANGED"]
            added = [c for c in drift if c[0] == "ADDED"]
            if added and config.on_schema_change == "fail":
                blocking += added
            for kind, column, old, new in drift:
                if (kind, column, old, new) in blocking:
                    action = "FAILED: fix the target or run a full refresh"
                elif kind == "ADDED":
                    action = "column added to target"
                else:
                    action = "kept in target; NULL for new rows"
                change(kind, column, old, new, action)
            if blocking:
                detail = ", ".join(f"{k} {c} ({o} -> {n})" for k, c, o, n in blocking)
                raise SchemaDriftError(f"{target}: schema change needs attention: {detail}")
            if added:
                columns = ", ".join(f"`{c}` {n}" for _, c, _, n in added)
                spark.sql(f"ALTER TABLE {target} ADD COLUMNS ({columns})")
        elif exists:
            target_columns = list(spark.table(target.replace("`", "")).dtypes)
            for kind, column, old, new in detect_schema_changes(stage_columns, target_columns):
                change(kind, column, old, new, "target replaced with the new schema")

        names = [name for name, _ in stage_columns]
        if replace:
            spark.sql(f"CREATE OR REPLACE TABLE {target} AS SELECT * FROM {stage}")
            inserted, updated = rows_read, 0
        elif rows_read == 0:
            inserted, updated = 0, 0
        elif spec.load == "update" or spec.keys:
            result = spark.sql(
                merge_sql(target, stage, names, spec.keys, update=spec.load == "update")
            ).collect()
            inserted, updated = _merge_counts(result)
        else:
            cols = ", ".join(f"`{c}`" for c in names)
            spark.sql(f"INSERT INTO {target} ({cols}) SELECT {cols} FROM {stage}")
            inserted, updated = rows_read, 0
        if spec.comment:
            spark.sql(f"COMMENT ON TABLE {target} IS {sql_literal(spec.comment)}")

        if incremental:
            watermark_to = watermark_from
            if rows_read:
                latest = _scalar(
                    spark,
                    f"SELECT date_format(MAX(`{spec.watermark}`), '{WATERMARK_FORMAT}') "
                    f"FROM {stage}",
                )
                if latest is not None:
                    watermark_to = check_watermark(str(latest))
            if watermark_to and watermark_to != watermark_from:
                ops.set_watermark(
                    config.system,
                    spec.source,
                    target,
                    str(spec.watermark),
                    watermark_to,
                    ctx.run_id,
                )
        status, error = "SUCCESS", None
        spark.sql(f"DROP TABLE IF EXISTS {stage}")
    except Exception as exc:
        status = "FAILED"
        error = f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=5)}"

    ops.record_schema_changes(changes)
    ops.record_run(
        RunRecord(
            run_id=ctx.run_id,
            job_run_id=ctx.job_run_id,
            project=ctx.project,
            source_system=config.system,
            source_table=spec.source,
            target_table=target,
            load_type=spec.load,
            status=status,
            rows_read=rows_read,
            rows_inserted=inserted,
            rows_updated=updated,
            watermark_column=spec.watermark,
            watermark_from=watermark_from,
            watermark_to=watermark_to,
            started_at=started,
            finished_at=_now(),
            duration_seconds=round(time.monotonic() - clock, 3),
            error_message=error,
        )
    )
    if status == "SUCCESS":
        log(
            f"{target}: {spec.load} read={rows_read} inserted={inserted} updated={updated} "
            f"watermark {watermark_from or '-'} -> {watermark_to or '-'}"
        )
    else:
        log(f"FAILED {target}: {error}")
    return IngestResult(
        spec.source,
        target,
        spec.load,
        status,
        rows_read,
        inserted,
        updated,
        watermark_from,
        watermark_to,
        tuple(changes),
        error,
    )


def ingest_sources(
    spark: Any,
    config_path: str | Path,
    values: Mapping[str, str],
    read: Reader,
    ctx: RunContext,
    tables: Iterable[str] | None = None,
    log: Callable[[str], None] = print,
) -> list[IngestResult]:
    """Validate the config, then ingest every (or the selected) table in order."""
    config = load_sources(config_path)
    problems = validate_sources(config)
    if problems:
        raise ValueError("invalid ingestion config:\n  " + "\n  ".join(problems))
    missing = [k for k in config.value_keys if k not in values]
    if missing:
        raise KeyError(f"missing values for {missing}")
    wanted = set(tables) if tables else {t.source for t in config.tables}
    unknown = wanted - {t.source for t in config.tables}
    if unknown:
        raise ValueError(f"unknown source table(s) {sorted(unknown)}")

    # Watermarks are rendered and compared in UTC.
    spark.conf.set("spark.sql.session.timeZone", "UTC")
    ops = OpsLog(spark, values[config.catalog_key], values[config.ops_schema_key])
    ops.ensure_tables()
    ops.register_sources(
        [
            {
                "source_system": config.system,
                "source_table": spec.source,
                "target_table": spec.target,
                "load_type": spec.load,
                "merge_keys": ", ".join(spec.keys) or None,
                "watermark_column": spec.watermark,
                "watermark_lag_minutes": config.watermark_lag_minutes if spec.watermark else None,
                "on_schema_change": config.on_schema_change,
                "comment": spec.comment or None,
            }
            for spec in config.tables
            if spec.source in wanted
        ]
    )
    log(f"ingestion run {ctx.run_id} ({config.system}, full_refresh={ctx.full_refresh})")
    results = [
        ingest_table(spark, config, spec, values, read, ops, ctx, log)
        for spec in config.tables
        if spec.source in wanted
    ]
    failed = [r for r in results if r.status != "SUCCESS"]
    if failed:
        names = ", ".join(r.source_table for r in failed)
        raise IngestionFailed(f"{len(failed)} of {len(results)} table(s) failed: {names}")
    return results


def snapshot_sources(
    spark: Any,
    config_path: str | Path,
    values: Mapping[str, str],
    from_catalog: str,
    refresh: bool = False,
    log: Callable[[str], None] = print,
    ctx: RunContext | None = None,
) -> tuple[list[str], list[str]]:
    """DEV: fill bronze from ``from_catalog`` (``prod_share``, PROD bronze via Delta Sharing).

    Bronze is frozen: a table DEV already has is kept unless ``refresh`` is set, so DEV data
    only changes on request and normal runs cost no clone or source traffic. A table DEV
    lacks (or every table, on refresh) is deep-cloned from ``from_catalog``; if the share
    does not have it either (a source not yet in PROD), it is ingested from the source.
    Returns the tables cloned and the *source* names the caller must ingest.

    With ``ctx``, every clone is recorded in ``ops.ingestion_runs`` (load_type ``snapshot``,
    rows = the cloned table's row count, watermark_to = its newest change), so the Platform
    Ops ingestion page shows when DEV bronze was copied and how old its data is.
    """
    config = load_sources(config_path)
    problems = validate_sources(config)
    if problems:
        raise ValueError("invalid ingestion config:\n  " + "\n  ".join(problems))
    catalog, schema = values[config.catalog_key], values[config.target_schema_key]
    if from_catalog == catalog:
        raise ValueError(f"cannot snapshot {catalog!r} from itself")
    ops = None
    if ctx is not None:
        ops = OpsLog(spark, catalog, values[config.ops_schema_key])
        ops.ensure_tables()
    copied, missing = [], []
    for spec in config.tables:
        target = qualified_name(catalog, schema, spec.target)
        if not refresh and spark.catalog.tableExists(f"{catalog}.{schema}.{spec.target}"):
            log(f"{target}: frozen, kept")
        elif spark.catalog.tableExists(f"{from_catalog}.{schema}.{spec.target}"):
            source = qualified_name(from_catalog, schema, spec.target)
            started, clock = _now(), time.monotonic()
            spark.sql(f"CREATE OR REPLACE TABLE {target} DEEP CLONE {source}")
            copied.append(target)
            log(f"{target}: cloned from {from_catalog}")
            if ops is not None and ctx is not None:
                rows = spark.sql(f"SELECT COUNT(*) FROM {target}").collect()[0][0]
                loaded_to = None  # newest source change in the copy: how stale DEV bronze is
                if spec.watermark:
                    column = validate_identifier(spec.watermark)
                    latest = spark.sql(
                        "SELECT date_format(to_utc_timestamp("
                        f"MAX(`{column}`), current_timezone()), '{WATERMARK_FORMAT}') FROM {target}"
                    ).collect()
                    if latest and latest[0][0]:
                        loaded_to = check_watermark(str(latest[0][0]))
                ops.record_run(
                    RunRecord(
                        run_id=ctx.run_id,
                        job_run_id=ctx.job_run_id,
                        project=ctx.project,
                        source_system=from_catalog,
                        source_table=spec.source,
                        target_table=target,
                        load_type="snapshot",
                        status="SUCCESS",
                        rows_read=int(rows),
                        rows_inserted=int(rows),
                        rows_updated=0,
                        watermark_column=spec.watermark,
                        watermark_from=None,
                        watermark_to=loaded_to,
                        started_at=started,
                        finished_at=_now(),
                        duration_seconds=round(time.monotonic() - clock, 3),
                    )
                )
        else:
            log(f"{target}: not in {from_catalog} yet, read from the source")
            missing.append(spec.source)
    return copied, missing
