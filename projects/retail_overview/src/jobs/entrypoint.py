"""Job entry point of the retail_overview bundle (shared commands: platform_common.job_entrypoint).

    python entrypoint.py <command> --catalog dev [options]

Shared commands used here: build-tables, data-quality, publish-metric-views. Project commands:

  load-targets     replace gold.retail_overview_kpi_target with src/targets/kpi_targets.yml
                   (KPI targets, health-score weights, alert thresholds; versioned in Git)
  quality-checks   reconciliation of the overview facts against finance, sales, scm, inventory
                   and forecasting gold

The same file runs locally (repo checkout) and in a serverless job, where the bundle
syncs ``projects/retail_overview`` and ``shared/python`` under ``${workspace.file_path}``.
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT = "retail_overview"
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


def cmd_load_targets(args, project: Path) -> None:
    from platform_common.job_entrypoint import spark_session
    from retail_overview import targets

    targets.load_and_write(
        spark_session(),
        args.catalog,
        args.gold_schema,
        project / "src" / "targets" / "kpi_targets.yml",
    )


def cmd_quality_checks(args, project: Path) -> None:
    from platform_common.job_entrypoint import spark_session
    from platform_common.quality import assert_all_passed, format_report, run_checks
    from retail_overview import checks

    spark = spark_session()
    results = run_checks(
        checks.build_checks(args.catalog, args.gold_schema),
        lambda sql: [tuple(row) for row in spark.sql(sql).collect()],
    )
    print(format_report(results))
    assert_all_passed(results)


# Project-specific commands: {"name": function(args, project_dir)}. The shared ones
# (build-tables, data-quality, publish-metric-views) are always available.
EXTRA = {"load-targets": cmd_load_targets, "quality-checks": cmd_quality_checks}


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    project = _bootstrap(_files_root(argv))
    from platform_common.job_entrypoint import run

    run(PROJECT, project, argv, EXTRA)


if __name__ == "__main__":
    main()
