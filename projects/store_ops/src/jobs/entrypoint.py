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
            "fct_store_ops_staffing_hour",
            "fct_store_ops_audit_month",
            "fct_store_ops_safety_month",
            "fct_store_ops_safety_type_month",
            "fct_store_ops_cash_cashier_month",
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
    checks += _phase_13_7_checks(s, g)
    return checks


def _phase_13_7_checks(s, g) -> list:
    """Staffing by hour, audits, safety and cash control against silver and the sales facts."""
    from platform_common.quality import Check, expect_at_most

    def stores(table: str, column: str = "store_id") -> str:
        return f"{g('dim_store')} AS ds ON ds.store_id = {table}.{column} AND ds.is_current"

    audits = s("store_ops_store_audits")
    incidents = s("store_ops_safety_incidents")
    cash = s("store_ops_cash_counts")
    return [
        Check(
            "audits_match_silver",
            f"SELECT ABS((SELECT SUM(audits) FROM {g('fct_store_ops_audit_month')}) "
            f"- (SELECT COUNT(*) FROM {audits} AS a JOIN {stores('a')})) "
            f"+ ABS((SELECT SUM(score_points) FROM {g('fct_store_ops_audit_month')}) "
            f"- (SELECT COALESCE(SUM(a.score), 0) FROM {audits} AS a JOIN {stores('a')})) "
            f"+ ABS((SELECT SUM(failed_items) FROM {g('fct_store_ops_audit_month')}) "
            f"- (SELECT COALESCE(SUM(a.failed_items), 0) FROM {audits} AS a JOIN {stores('a')})) "
            f"+ ABS((SELECT SUM(checklist_items) FROM {g('fct_store_ops_audit_month')}) "
            f"- (SELECT COALESCE(SUM(a.checklist_items), 0) FROM {audits} AS a "
            f"JOIN {stores('a')}))",
            expect_at_most(0),
            "gold audits, scores and checklist and failed items = silver (no audit lost or "
            "counted twice)",
        ),
        Check(
            "safety_month_matches_silver",
            f"SELECT ABS((SELECT SUM(incidents) FROM {g('fct_store_ops_safety_month')}) "
            f"- (SELECT COUNT(*) FROM {incidents})) "
            f"+ ABS((SELECT SUM(lost_time_hours) FROM {g('fct_store_ops_safety_month')}) "
            f"- (SELECT COALESCE(SUM(lost_time_hours), 0) FROM {incidents})) "
            f"+ ABS((SELECT SUM(severe_incidents) FROM {g('fct_store_ops_safety_month')}) "
            f"- (SELECT COUNT(*) FROM {incidents} WHERE severity = 'SEVERE')) "
            f"+ ABS((SELECT SUM(near_misses) FROM {g('fct_store_ops_safety_month')}) "
            f"- (SELECT COUNT(*) FROM {incidents} WHERE severity = 'NEAR_MISS'))",
            expect_at_most(0.01),
            "gold incidents, severities and lost-time hours = silver (stores and DCs)",
        ),
        Check(
            "safety_type_month_matches_silver",
            f"SELECT ABS((SELECT SUM(incidents) FROM {g('fct_store_ops_safety_type_month')}) "
            f"- (SELECT COUNT(*) FROM {incidents})) "
            f"+ ABS((SELECT SUM(lost_time_hours) FROM {g('fct_store_ops_safety_type_month')}) "
            f"- (SELECT COALESCE(SUM(lost_time_hours), 0) FROM {incidents}))",
            expect_at_most(0.01),
            "the type and severity fact carries every incident and lost-time hour of silver",
        ),
        Check(
            "safety_hours_match_shift_fact",
            f"SELECT ABS((SELECT SUM(hours_worked) FROM {g('fct_store_ops_safety_month')}) "
            f"- (SELECT SUM(worked_hours) FROM {g('fct_store_ops_shift_day')}))",
            expect_at_most(0.01),
            "hours worked next to the incidents = hours worked in the shift fact (the incident "
            "rate denominator)",
        ),
        Check(
            "cash_counts_match_silver",
            f"SELECT ABS((SELECT SUM(counts_done) FROM {g('fct_store_ops_cash_cashier_month')}) "
            f"- (SELECT COUNT(*) FROM {cash} AS c JOIN {stores('c')})) "
            f"+ ABS((SELECT SUM(cash_difference) FROM {g('fct_store_ops_cash_cashier_month')}) "
            f"- (SELECT COALESCE(SUM(c.difference), 0) FROM {cash} AS c JOIN {stores('c')})) "
            f"+ ABS((SELECT SUM(cash_expected) FROM {g('fct_store_ops_cash_cashier_month')}) "
            f"- (SELECT COALESCE(SUM(c.expected_cash), 0) FROM {cash} AS c JOIN {stores('c')})) "
            f"+ ABS((SELECT SUM(cash_counted) FROM {g('fct_store_ops_cash_cashier_month')}) "
            f"- (SELECT COALESCE(SUM(c.counted_cash), 0) FROM {cash} AS c JOIN {stores('c')}))",
            expect_at_most(0.01),
            "gold cash counts, expected, counted cash and difference = silver",
        ),
        Check(
            "cash_difference_is_counted_minus_expected",
            f"SELECT ABS((SELECT SUM(cash_difference) "
            f"FROM {g('fct_store_ops_cash_cashier_month')}) "
            f"- (SELECT SUM(cash_counted) - SUM(cash_expected) "
            f"FROM {g('fct_store_ops_cash_cashier_month')}))",
            expect_at_most(0.01),
            "difference = counted - expected in the gold fact, in total",
        ),
        Check(
            "cash_voids_match_sales_fact",
            f"SELECT ABS((SELECT SUM(voids) FROM {g('fct_store_ops_cash_cashier_month')}) "
            f"- (SELECT COALESCE(SUM(v.voids), 0) FROM {g('fct_sales_void_cashier_day')} AS v))",
            expect_at_most(0),
            "the cashier scorecard carries every till void of the sales fact (cashier voids)",
        ),
        Check(
            "staffing_hour_receipts_match_sales_fact",
            f"SELECT ABS((SELECT SUM(transactions) FROM {g('fct_store_ops_staffing_hour')}) "
            f"- (SELECT COALESCE(SUM(h.transactions), 0) FROM {g('fct_sales_store_hour')} AS h "
            f"WHERE h.store_id IN (SELECT store_id FROM {g('fct_store_ops_shift_day')}) "
            f"AND h.business_date >= (SELECT MIN(work_date) FROM {g('fct_store_ops_shift_day')}))) "
            f"+ ABS((SELECT SUM(required_staff_hours) FROM {g('fct_store_ops_staffing_hour')}) "
            f"- (SELECT SUM(GREATEST(1.0, transactions / 1.2)) "
            f"FROM {g('fct_store_ops_staffing_hour')})) "
            f"+ ABS((SELECT SUM(gap_staff_hours) FROM {g('fct_store_ops_staffing_hour')}) "
            f"- (SELECT SUM(scheduled_staff_hours) - SUM(required_staff_hours) "
            f"FROM {g('fct_store_ops_staffing_hour')}))",
            expect_at_most(0.01),
            "receipts next to the staff hours = the sales hour fact; required staff hours follow "
            "the standard; gap = scheduled - required",
        ),
        Check(
            "staffing_hours_within_planned_hours",
            f"SELECT GREATEST(0, (SELECT SUM(scheduled_staff_hours) "
            f"FROM {g('fct_store_ops_staffing_hour')}) "
            f"- (SELECT COALESCE(SUM(timestampdiff(SECOND, sh.planned_start, sh.planned_end)), 0) "
            f"/ 3600.0 FROM {s('store_ops_shifts')} AS sh JOIN {stores('sh', 'location_id')}))",
            expect_at_most(0.01),
            "scheduled staff hours in the trading hours never exceed the planned shift hours of "
            "silver (no shift counted twice)",
        ),
    ]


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
