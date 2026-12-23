"""Shared job entry point: the commands every project bundle runs as Python job tasks.

A project's ``src/jobs/entrypoint.py`` only puts ``shared/python`` on ``sys.path`` and calls
:func:`run` with its name and any project-specific commands::

    run("sales", project_dir, argv, extra={"quality-checks": cmd_quality_checks})

Commands (``python entrypoint.py <command> --catalog dev [options]``)
  ingest                copy the source tables into bronze over JDBC (src/ingestion/sources.yml);
                        with --snapshot-from (DEV: prod_share), deep-clone that catalog's bronze
                        tables DEV lacks and ingest only what it lacks too; DEV stays frozen
  build-tables          build silver/gold Delta tables from src/tables/tables.yml
  data-quality          measure DQX rules (src/quality/dq_checks.yml) into the ops schema;
                        --layers limits the layers, enforced rules that fail stop the task
  publish-metric-views  CREATE OR REPLACE the metric views in src/metric_views/ in the
                        semantic schema (created if missing), then drop the views listed in
                        src/metric_views/retire.yml

A project without one of the config files simply does not use that command.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

Command = Callable[[argparse.Namespace, Path], None]


def spark_session() -> Any:
    from pyspark.sql import SparkSession

    return SparkSession.builder.getOrCreate()


def values(args: argparse.Namespace) -> dict[str, str]:
    """The placeholder values every config file may use."""
    return {
        "catalog": args.catalog,
        "bronze_schema": args.bronze_schema,
        "silver_schema": args.silver_schema,
        "gold_schema": args.gold_schema,
        "semantic_schema": args.semantic_schema,
        "ops_schema": args.ops_schema,
    }


def secret_reader(scope: str) -> Callable[[str], str]:
    """``key -> value`` from a Databricks secret scope (values are redacted in job logs)."""
    try:
        from databricks.sdk.runtime import dbutils
    except ImportError:  # pragma: no cover - older runtimes
        from pyspark.dbutils import DBUtils

        dbutils = DBUtils(spark_session())
    return lambda key: dbutils.secrets.get(scope, key)


def _layers(args: argparse.Namespace) -> list[str] | None:
    return [layer.strip() for layer in args.layers.split(",")] if args.layers else None


def cmd_ingest(
    args: argparse.Namespace, project: Path, secret: Callable[[str], str] | None = None
) -> None:
    from platform_common.ingestion import (
        RunContext,
        ingest_sources,
        jdbc_reader,
        jdbc_url,
        load_sources,
        snapshot_sources,
    )

    config_path = project / "src" / "ingestion" / "sources.yml"
    tables = [t.strip() for t in args.tables.split(",")] if args.tables else None
    if args.snapshot_from:
        copied, missing = snapshot_sources(
            spark_session(),
            config_path,
            values(args),
            args.snapshot_from,
            args.refresh_snapshot,
            ctx=RunContext(job_run_id=args.job_run_id, project=args.project),
        )
        print(f"snapshot: {len(copied)} table(s) cloned from {args.snapshot_from}")
        if not missing:
            return
        # A new source has no PROD table (nor share table) yet: load it from the source.
        print(f"not in {args.snapshot_from} yet, ingesting from the source: {', '.join(missing)}")
        tables = missing
    if not args.secret_scope:
        raise ValueError("ingest needs --secret-scope (e.g. neon-prod) or --snapshot-from")
    secret = secret or secret_reader(args.secret_scope)
    spark = spark_session()
    url = jdbc_url(
        "postgresql",
        f"{secret('host')}:5432",
        secret("database"),
        {"sslmode": "require", "connectTimeout": 30},
    )
    fetch_size = load_sources(config_path).fetch_size
    results = ingest_sources(
        spark,
        config_path,
        values(args),
        jdbc_reader(spark, url, secret("user"), secret("password"), fetch_size),
        RunContext(
            job_run_id=args.job_run_id, project=args.project, full_refresh=args.full_refresh
        ),
        tables=tables,
    )
    print(f"ingested {len(results)} table(s)")


def cmd_data_quality(args: argparse.Namespace, project: Path, engine: Any = None) -> None:
    from platform_common.dq import DQContext, run_quality

    if engine is None:  # DQX is installed only in the data-quality tasks' environment
        from databricks.labs.dqx.engine import DQEngine
        from databricks.sdk import WorkspaceClient

        engine = DQEngine(WorkspaceClient())
    results = run_quality(
        spark_session(),
        project / "src" / "quality" / "dq_checks.yml",
        values(args),
        engine,
        DQContext(job_run_id=args.job_run_id, project=args.project),
        ops_schema=args.ops_schema,
        layers=_layers(args),
    )
    print(f"checked {len(results)} rule(s)")


def run_quality_checks(checks: Sequence[Any]) -> None:
    """Run a project's checks on Spark, print the report and fail the task if one failed."""
    from platform_common.quality import assert_all_passed, format_report, run_checks

    spark = spark_session()
    results = run_checks(checks, lambda sql: [tuple(row) for row in spark.sql(sql).collect()])
    print(format_report(results))
    assert_all_passed(results)


def cmd_build_tables(args: argparse.Namespace, project: Path) -> None:
    from platform_common.tables import build_tables

    results = build_tables(
        spark_session(),
        project / "src" / "tables" / "tables.yml",
        values(args),
        layers=_layers(args),
        project=args.project,
    )
    print(f"built {len(results)} table(s)")


def cmd_publish_metric_views(args: argparse.Namespace, project: Path, spark: Any = None) -> None:
    from platform_common.identifiers import qualified_name
    from platform_common.metric_views import (
        create_statement,
        load_definitions,
        load_plain_views,
        load_retired,
        plain_view_statement,
    )
    from platform_common.retire import drop_retired

    directory = project / "src" / "metric_views"
    definitions = load_definitions(directory)
    plain_views = load_plain_views(directory)
    retired = load_retired(
        directory, [d.name for d in definitions] + [name for name, _ in plain_views]
    )
    spark = spark or spark_session()
    schema = args.semantic_schema
    # Business users are granted this schema only (metric views read gold as their owner).
    spark.sql(f"CREATE SCHEMA IF NOT EXISTS {qualified_name(args.catalog, schema)}")
    for definition in definitions:
        spark.sql(create_statement(definition, args.catalog, schema, values(args)))
        print(f"published metric view {args.catalog}.{schema}.{definition.name}")
    for name, select in plain_views:
        spark.sql(plain_view_statement(name, select, args.catalog, schema, values(args)))
        print(f"published view {args.catalog}.{schema}.{name}")
    # The dashboards' status datasets read it: (re)create it here so a project never
    # waits for the governance job (which CI runs last) or a fresh catalog lacks it.
    from platform_common.data_status import create_view

    create_view(spark, args.catalog, args.ops_schema, args.gold_schema, schema)
    drop_retired(spark, retired, args.catalog, values(args))


COMMANDS: dict[str, Command] = {
    "ingest": cmd_ingest,
    "build-tables": cmd_build_tables,
    "data-quality": cmd_data_quality,
    "publish-metric-views": cmd_publish_metric_views,
}


def _flag(value: str) -> bool:
    if value.lower() not in ("true", "false"):
        raise argparse.ArgumentTypeError(f"expected true or false, got {value!r}")
    return value.lower() == "true"


def parse_args(
    project: str, argv: list[str] | None = None, commands: Mapping[str, Command] = COMMANDS
) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=f"Job tasks of the {project} bundle")
    parser.add_argument("command", choices=sorted(commands))
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--bronze-schema", default="bronze")
    parser.add_argument("--silver-schema", default="silver")
    parser.add_argument("--gold-schema", default="gold")
    parser.add_argument("--semantic-schema", default="semantic")
    parser.add_argument("--ops-schema", default="ops")
    parser.add_argument("--files-root", help="bundle file path (${workspace.file_path})")
    parser.add_argument(
        "--layers", help="build-tables / data-quality: comma-separated layers (default all)"
    )
    parser.add_argument("--secret-scope", help="ingest: secret scope with the source login")
    parser.add_argument("--tables", help="ingest: comma-separated source tables (default all)")
    parser.add_argument("--job-run-id", help="ingest / data-quality: job run id, for the ops log")
    parser.add_argument(
        "--full-refresh",
        type=_flag,
        nargs="?",
        const=True,
        default=False,
        help="ingest: true = ignore watermarks and replace every bronze table (after a re-seed)",
    )
    parser.add_argument(
        "--snapshot-from",
        default="",
        help="ingest: clone bronze from this catalog instead of the source (DEV: prod_share)",
    )
    parser.add_argument(
        "--refresh-snapshot",
        type=_flag,
        default=False,
        help="ingest: true = re-clone every table; default keeps existing (frozen) tables",
    )
    args = parser.parse_args(argv)
    args.project = project
    return args


def run(
    project: str,
    project_dir: Path,
    argv: list[str] | None = None,
    extra: Mapping[str, Command] | None = None,
) -> None:
    """Parse ``argv`` and run the command (shared ones plus the project's ``extra``)."""
    commands = {**COMMANDS, **(extra or {})}
    args = parse_args(project, argv, commands)
    commands[args.command](args, project_dir)
