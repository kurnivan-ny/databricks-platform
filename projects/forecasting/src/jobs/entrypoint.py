"""Job entry point of the forecasting bundle (shared commands: platform_common.job_entrypoint).

    python entrypoint.py <command> --catalog dev [options]

Shared commands used here: data-quality, publish-metric-views. Project commands:

  build-features   weekly demand (sold + lost units) per store, channel, category from gold
                   fct_sales_product_day, fct_inventory_loss_day and dim_product (closed weeks only)
  train            train the demand model when due and register it in Unity Catalog (MLflow);
                   --full-refresh=true forces a training run
  score            forecast the next weeks with the champion model (seasonal naive without one)
  evaluate         forecast vs actual per store, channel, category, week, horizon (as-of)
  quality-checks   sanity and reconciliation checks

The same file runs locally (repo checkout) and in a serverless job, where the bundle
syncs ``projects/forecasting`` and ``shared/python`` under ``${workspace.file_path}``.
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT = "forecasting"
PROJECT_REL = Path("projects") / PROJECT


def _files_root(argv: list[str]) -> str | None:
    for i, arg in enumerate(argv):
        if arg.startswith("--files-root="):
            return arg.split("=", 1)[1]
        if arg == "--files-root" and i + 1 < len(argv):
            return argv[i + 1]
    return None


def _bootstrap(files_root: str | None) -> Path:
    """Put the project's ``src`` and ``shared/python`` on sys.path; return the project dir."""
    roots = []
    if files_root:
        roots.append(Path(files_root))
    if "__file__" in globals():
        roots.append(Path(__file__).resolve().parents[4])  # .../projects/<p>/src/jobs/x.py
    for root in roots:
        project, shared = root / PROJECT_REL, root / "shared" / "python"
        if (project / "src").is_dir() and (shared / "platform_common").is_dir():
            for path in (project / "src", shared):
                if str(path) not in sys.path:
                    sys.path.insert(0, str(path))
            return project
    raise RuntimeError(f"cannot locate project sources under any of {roots}")


def _context(args, project: Path):
    from forecasting import pipeline

    config = pipeline.load_config(project / "src" / "config.yml")
    names = pipeline.Names(args.catalog, args.silver_schema, args.gold_schema, args.semantic_schema)
    return pipeline, config, names


def cmd_build_features(args, project: Path) -> None:
    from platform_common.job_entrypoint import spark_session

    pipeline, _, names = _context(args, project)
    series = pipeline.build_features_step(spark_session(), names)
    print(f"{len(series)} weekly rows, {series['store_id'].nunique()} stores")


def cmd_train(args, project: Path) -> None:
    from platform_common.job_entrypoint import spark_session

    pipeline, config, names = _context(args, project)
    row = pipeline.train_step(
        spark_session(), names, config, args.job_run_id or "", force=args.full_refresh
    )
    print("no training needed" if row is None else f"trained: {row}")


def cmd_score(args, project: Path) -> None:
    from platform_common.job_entrypoint import spark_session

    pipeline, config, names = _context(args, project)
    forecast = pipeline.score_step(spark_session(), names, config, args.job_run_id or "")
    method = forecast["forecast_method"].iloc[0] if len(forecast) else "none"
    print(f"{len(forecast)} forecast rows ({method})")


def cmd_evaluate(args, project: Path) -> None:
    from platform_common.job_entrypoint import spark_session

    pipeline, _, names = _context(args, project)
    accuracy = pipeline.evaluate_step(spark_session(), names)
    print(f"{len(accuracy)} accuracy rows")


def cmd_quality_checks(args, project: Path) -> None:
    from platform_common.job_entrypoint import spark_session
    from platform_common.quality import assert_all_passed, format_report, run_checks

    pipeline, _, names = _context(args, project)
    spark = spark_session()
    results = run_checks(
        pipeline.build_checks(names), lambda sql: [tuple(row) for row in spark.sql(sql).collect()]
    )
    print(format_report(results))
    assert_all_passed(results)


# Project-specific commands: {"name": function(args, project_dir)}. The shared ones
# (data-quality, publish-metric-views) are always available.
EXTRA = {
    "build-features": cmd_build_features,
    "train": cmd_train,
    "score": cmd_score,
    "evaluate": cmd_evaluate,
    "quality-checks": cmd_quality_checks,
}


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    project = _bootstrap(_files_root(argv))
    from platform_common.job_entrypoint import run

    run(PROJECT, project, argv, EXTRA)


if __name__ == "__main__":
    main()
