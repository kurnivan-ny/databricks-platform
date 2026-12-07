"""Single entry point for every Python job task of the sales bundle.

    python entrypoint.py <command> --catalog dev [options]

Commands
  ingest                copy the Neon POS tables into bronze over JDBC (src/ingestion/sources.yml);
                        with --snapshot-from, copy that catalog's bronze tables instead (DEV)
  build-tables          build silver/gold Delta tables from src/tables/tables.yml
  data-quality          measure DQX rules (src/quality/dq_checks.yml) into the ops schema;
                        --layers limits the layers, enforced rules that fail stop the task
  publish-metric-views  CREATE OR REPLACE the metric views in src/metric_views/
  quality-checks        run integration checks (KPIs vs Python reference, reconciliations)

The same file runs locally (repo checkout) and in a serverless job, where the bundle
syncs ``projects/sales`` and ``shared/python`` under ``${workspace.file_path}``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_REL = Path("projects") / "sales"


def _bootstrap(files_root: str | None) -> Path:
    """Put the project's ``src`` and ``shared/python`` on sys.path; return the project dir."""
    roots = []
    if files_root:
        roots.append(Path(files_root))
    if "__file__" in globals():
        roots.append(Path(__file__).resolve().parents[4])  # .../projects/sales/src/jobs/x.py
    for root in roots:
        project, shared = root / PROJECT_REL, root / "shared" / "python"
        if (project / "src" / "sales").is_dir() and shared.is_dir():
            for path in (project / "src", shared):
                if str(path) not in sys.path:
                    sys.path.insert(0, str(path))
            return project
    raise RuntimeError(f"cannot locate project sources under any of {roots}")


def _spark():
    from pyspark.sql import SparkSession

    return SparkSession.builder.getOrCreate()


def _values(args: argparse.Namespace) -> dict[str, str]:
    return {
        "catalog": args.catalog,
        "bronze_schema": args.bronze_schema,
        "silver_schema": args.silver_schema,
        "gold_schema": args.gold_schema,
        "ops_schema": args.ops_schema,
    }


def _secret_reader(scope: str):
    """``key -> value`` from a Databricks secret scope (values are redacted in job logs)."""
    try:
        from databricks.sdk.runtime import dbutils
    except ImportError:  # pragma: no cover - older runtimes
        from pyspark.dbutils import DBUtils

        dbutils = DBUtils(_spark())
    return lambda key: dbutils.secrets.get(scope, key)


def cmd_ingest(args: argparse.Namespace, project: Path, secret=None) -> None:
    from platform_common.ingestion import (
        RunContext,
        ingest_sources,
        jdbc_reader,
        jdbc_url,
        load_sources,
    )

    config_path = project / "src" / "ingestion" / "sources.yml"
    if args.snapshot_from:
        from platform_common.ingestion import snapshot_sources

        copied = snapshot_sources(
            _spark(), config_path, _values(args), args.snapshot_from, args.refresh_snapshot
        )
        print(f"snapshot: {len(copied)} table(s) copied from {args.snapshot_from}")
        return
    if not args.secret_scope:
        raise ValueError("ingest needs --secret-scope (e.g. neon-prod) or --snapshot-from")
    secret = secret or _secret_reader(args.secret_scope)
    spark = _spark()
    url = jdbc_url(
        "postgresql",
        f"{secret('host')}:5432",
        secret("database"),
        {"sslmode": "require", "connectTimeout": 30},
    )
    fetch_size = load_sources(config_path).fetch_size
    tables = [t.strip() for t in args.tables.split(",")] if args.tables else None
    results = ingest_sources(
        spark,
        config_path,
        _values(args),
        jdbc_reader(spark, url, secret("user"), secret("password"), fetch_size),
        RunContext(job_run_id=args.job_run_id, project="sales", full_refresh=args.full_refresh),
        tables=tables,
    )
    print(f"ingested {len(results)} table(s)")


def cmd_data_quality(args: argparse.Namespace, project: Path, engine=None) -> None:
    from platform_common.dq import DQContext, run_quality

    if engine is None:  # DQX is installed only in the data_quality task's environment
        from databricks.labs.dqx.engine import DQEngine
        from databricks.sdk import WorkspaceClient

        engine = DQEngine(WorkspaceClient())
    results = run_quality(
        _spark(),
        project / "src" / "quality" / "dq_checks.yml",
        _values(args),
        engine,
        DQContext(job_run_id=args.job_run_id, project="sales"),
        ops_schema=args.ops_schema,
        layers=[layer.strip() for layer in args.layers.split(",")] if args.layers else None,
    )
    print(f"checked {len(results)} rule(s)")


def cmd_build_tables(args: argparse.Namespace, project: Path) -> None:
    from platform_common.tables import build_tables

    layers = [layer.strip() for layer in args.layers.split(",")] if args.layers else None
    results = build_tables(
        _spark(),
        project / "src" / "tables" / "tables.yml",
        _values(args),
        layers=layers,
    )
    print(f"built {len(results)} table(s)")


def cmd_publish_metric_views(args: argparse.Namespace, project: Path) -> None:
    from platform_common.metric_views import create_statement, load_definitions

    spark = _spark()
    definitions = load_definitions(project / "src" / "metric_views")
    for definition in definitions:
        spark.sql(create_statement(definition, args.catalog, args.gold_schema, _values(args)))
        print(f"published metric view {args.catalog}.{args.gold_schema}.{definition.name}")


def cmd_quality_checks(args: argparse.Namespace, project: Path) -> None:
    from platform_common.quality import assert_all_passed, format_report, run_checks
    from sales.checks import build_checks

    spark = _spark()
    results = run_checks(
        build_checks(args.catalog, args.silver_schema, args.gold_schema),
        lambda sql: [tuple(row) for row in spark.sql(sql).collect()],
    )
    print(format_report(results))
    assert_all_passed(results)


COMMANDS = {
    "ingest": cmd_ingest,
    "data-quality": cmd_data_quality,
    "build-tables": cmd_build_tables,
    "publish-metric-views": cmd_publish_metric_views,
    "quality-checks": cmd_quality_checks,
}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--bronze-schema", default="bronze")
    parser.add_argument("--silver-schema", default="silver")
    parser.add_argument("--gold-schema", default="gold")
    parser.add_argument("--ops-schema", default="ops")
    parser.add_argument("--files-root", help="bundle file path (${workspace.file_path})")
    parser.add_argument(
        "--layers", help="build-tables / data-quality: comma-separated layers (default all)"
    )
    parser.add_argument("--secret-scope", help="ingest: secret scope with the source login")
    parser.add_argument("--tables", help="ingest: comma-separated source tables (default all)")
    parser.add_argument("--job-run-id", help="ingest / data-quality: job run id, for the ops log")
    parser.add_argument(
        "--full-refresh", action="store_true", help="ingest: ignore watermarks, reload all"
    )
    parser.add_argument(
        "--snapshot-from",
        default="",
        help="ingest: copy bronze from this catalog instead of the source (DEV: prod)",
    )
    parser.add_argument(
        "--refresh-snapshot",
        type=lambda v: v.lower() == "true",
        default=False,
        help="ingest: true = re-copy the snapshot; default keeps the frozen copy",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    project = _bootstrap(args.files_root)
    COMMANDS[args.command](args, project)


if __name__ == "__main__":
    main()
