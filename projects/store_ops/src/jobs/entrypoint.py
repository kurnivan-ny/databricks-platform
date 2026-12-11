"""Job entry point of the store_ops bundle (shared commands: platform_common.job_entrypoint).

    python entrypoint.py <command> --catalog dev [options]

Shared commands (ingest, build-tables, data-quality, publish-metric-views) live in
``platform_common.job_entrypoint``. This file only finds the code and adds the commands
that belong to store_ops:

  quality-checks        reconcile every gold fact with its silver source tables

The same file runs locally (repo checkout) and in a serverless job, where the bundle
syncs ``projects/store_ops`` and ``shared/python`` under ``${workspace.file_path}``.
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT = "store_ops"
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


def build_checks(catalog: str, silver: str, gold: str) -> list:
    """The reconciliation checks: gold facts are not empty and add up to silver."""
    from platform_common.identifiers import qualified_name
    from platform_common.quality import Check, expect_at_most, expect_positive, expect_zero

    def s(table: str) -> str:
        return qualified_name(catalog, silver, table)

    def g(table: str) -> str:
        return qualified_name(catalog, gold, table)

    def stores(alias: str) -> str:
        """Join to the current stores (keeps stores, drops DC staff and DC shifts)."""
        return f"{g('dim_store')} AS ds ON ds.store_id = {alias}.location_id AND ds.is_current"

    checks = [
        Check(f"{table}_not_empty", f"SELECT COUNT(*) FROM {g(table)}", expect_positive())
        for table in (
            "fct_store_ops_shift_day",
            "fct_store_ops_labour_location_day",
            "fct_store_ops_headcount_month",
        )
    ]
    checks += [
        Check(
            "shifts_and_hours_match_silver",
            f"SELECT ABS((SELECT SUM(scheduled_shifts) FROM {g('fct_store_ops_shift_day')}) "
            f"- (SELECT COUNT(*) FROM {s('store_ops_shifts')} AS sh "
            f"JOIN {s('store_ops_employees')} AS e ON e.employee_id = sh.employee_id "
            f"JOIN {stores('sh')})) "
            f"+ ABS((SELECT SUM(absent_shifts + sick_shifts) FROM {g('fct_store_ops_shift_day')}) "
            f"- (SELECT COUNT(*) FROM {s('store_ops_shifts')} AS sh "
            f"JOIN {s('store_ops_employees')} AS e ON e.employee_id = sh.employee_id "
            f"JOIN {stores('sh')} WHERE sh.status <> 'WORKED')) "
            f"+ ABS((SELECT SUM(worked_hours) FROM {g('fct_store_ops_shift_day')}) "
            f"- (SELECT COALESCE(SUM(timestampdiff(SECOND, sh.actual_start, sh.actual_end)), 0) "
            f"/ 3600.0 FROM {s('store_ops_shifts')} AS sh "
            f"JOIN {s('store_ops_employees')} AS e ON e.employee_id = sh.employee_id "
            f"JOIN {stores('sh')} WHERE sh.status = 'WORKED'))",
            expect_at_most(0.01),
            "gold store shifts, missed shifts and worked hours = silver (no shift lost or "
            "counted twice; DC shifts excluded)",
        ),
        Check(
            "labour_cost_matches_silver",
            f"SELECT ABS((SELECT SUM(labour_cost) FROM {g('fct_store_ops_shift_day')}) "
            f"- (SELECT COALESCE(SUM((timestampdiff(SECOND, sh.actual_start, sh.actual_end) "
            f"/ 3600.0 + 0.5 * sh.overtime_hours) * e.hourly_rate), 0) "
            f"FROM {s('store_ops_shifts')} AS sh "
            f"JOIN {s('store_ops_employees')} AS e ON e.employee_id = sh.employee_id "
            f"JOIN {stores('sh')} WHERE sh.status = 'WORKED'))",
            expect_at_most(0.01),
            "gold labour cost (worked hours + 0.5 x overtime, times the hourly rate) = silver",
        ),
        Check(
            "store_day_labour_equals_role_day_labour",
            f"SELECT ABS((SELECT SUM(labour_cost) FROM {g('fct_store_ops_labour_location_day')}) "
            f"- (SELECT SUM(labour_cost) FROM {g('fct_store_ops_shift_day')})) "
            f"+ ABS((SELECT SUM(worked_hours) FROM {g('fct_store_ops_labour_location_day')}) "
            f"- (SELECT SUM(worked_hours) FROM {g('fct_store_ops_shift_day')}))",
            expect_at_most(0.01),
            "the finance-facing store-day fact carries every hour and dollar of the role fact",
        ),
        Check(
            "store_day_sales_match_sales_fact",
            f"SELECT ABS((SELECT SUM(net_sales) "
            f"FROM {g('fct_store_ops_labour_location_day')}) "
            f"- (SELECT COALESCE(SUM(x.net_sales), 0) FROM {g('fct_sales_store_day')} AS x "
            f"WHERE x.channel = 'STORE' AND EXISTS (SELECT 1 FROM "
            f"{g('fct_store_ops_labour_location_day')} AS l WHERE l.store_id = x.store_id "
            f"AND l.work_date = x.business_date)))",
            expect_at_most(0.01),
            "net sales next to the labour hours = the sales fact on the same store-days",
        ),
        Check(
            "headcount_joiners_and_leavers_match_silver",
            f"SELECT ABS((SELECT SUM(joiners) FROM {g('fct_store_ops_headcount_month')}) "
            f"- (SELECT COUNT(*) FROM {s('store_ops_employees')} AS e "
            f"JOIN {stores('e')} "
            f"WHERE e.hired_at >= (SELECT MIN(month) FROM {g('fct_store_ops_headcount_month')}))) "
            f"+ ABS((SELECT SUM(leavers) FROM {g('fct_store_ops_headcount_month')}) "
            f"- (SELECT COUNT(*) FROM {s('store_ops_employees')} AS e "
            f"JOIN {stores('e')} WHERE e.left_at IS NOT NULL "
            f"AND e.left_at >= (SELECT MIN(month) FROM {g('fct_store_ops_headcount_month')})))",
            expect_zero(),
            "gold joiners and leavers = silver employees hired or gone in the covered months",
        ),
    ]
    return checks


def cmd_quality_checks(args, project: Path) -> None:
    from platform_common.job_entrypoint import spark_session
    from platform_common.quality import assert_all_passed, format_report, run_checks

    spark = spark_session()
    results = run_checks(
        build_checks(args.catalog, args.silver_schema, args.gold_schema),
        lambda sql: [tuple(row) for row in spark.sql(sql).collect()],
    )
    print(format_report(results))
    assert_all_passed(results)


# Project-specific commands: {"name": function(args, project_dir)}. The shared ones
# (ingest, build-tables, data-quality, publish-metric-views) are always available.
EXTRA = {"quality-checks": cmd_quality_checks}


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    project = _bootstrap(_files_root(argv))
    from platform_common.job_entrypoint import run

    run(PROJECT, project, argv, EXTRA)


if __name__ == "__main__":
    main()
