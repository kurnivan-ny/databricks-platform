"""Job entry point of the finance bundle (shared commands: platform_common.job_entrypoint).

    python entrypoint.py <command> --catalog dev [options]

Shared commands (ingest, build-tables, data-quality, publish-metric-views) live in
``platform_common.job_entrypoint``. This file only finds the code and adds the commands
that belong to finance:

  quality-checks        reconcile revenue with the sales project and expenses with the source

The same file runs locally (repo checkout) and in a serverless job, where the bundle
syncs ``projects/finance`` and ``shared/python`` under ``${workspace.file_path}``.
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT = "finance"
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


def build_checks(catalog: str, silver_schema: str, gold_schema: str) -> list:
    """The reconciliation checks of the P&L (revenue, expenses, staff cost from store_ops)."""
    from platform_common.identifiers import qualified_name
    from platform_common.quality import Check, expect_at_most, expect_positive

    gold = qualified_name(catalog, gold_schema, "fct_finance_store_month")
    sales = qualified_name(catalog, gold_schema, "fct_sales_store_month")
    labour = qualified_name(catalog, gold_schema, "fct_store_ops_labour_location_day")
    expenses = qualified_name(catalog, silver_schema, "finance_store_expenses")
    checks = [
        Check("gold_pnl_not_empty", f"SELECT COUNT(*) FROM {gold}", expect_positive()),
        Check(
            "net_sales_equals_sales_project",
            f"SELECT ABS((SELECT SUM(net_sales) FROM {gold})"
            f" - (SELECT SUM(net_sales) FROM {sales}))",
            expect_at_most(0.01),
            "finance revenue = sales revenue (one definition of net sales)",
        ),
        Check(
            "opex_equals_booked_expenses_plus_labour",
            # only months the P&L covers; the booked STAFF rows are excluded (staff cost comes
            # from store_ops, so counting them as well would double count)
            f"SELECT ABS((SELECT SUM(opex) FROM {gold}) - (SELECT SUM(e.amount) FROM {expenses} e "
            "WHERE e.category <> 'STAFF' "
            f"AND EXISTS (SELECT 1 FROM {gold} g WHERE g.store_id = e.store_id "
            "AND g.month = e.expense_month))"
            f" - (SELECT SUM(staff_cost) FROM {gold}))",
            expect_at_most(0.01),
            "P&L operating expenses = booked rent, utilities and marketing + staff cost",
        ),
        Check(
            "staff_cost_equals_store_ops_labour_cost",
            f"SELECT COALESCE(MAX(ABS(g.staff_cost - COALESCE(l.labour_cost, 0))), 0) "
            f"FROM {gold} AS g LEFT JOIN (SELECT store_id, month, ROUND(SUM(labour_cost), 2) "
            f"AS labour_cost FROM {labour} GROUP BY store_id, month) AS l "
            "ON l.store_id = g.store_id AND l.month = g.month",
            expect_at_most(0.005),
            "P&L staff cost = store_ops labour cost per store and month (nothing from STAFF rows)",
        ),
        Check(
            "store_ops_labour_equals_source_staff_expense",
            # Per store-month, hr.shifts x rate (store_ops) against the simulator's booked STAFF
            # row, which it derives from the same shifts. They differ by rounding only: the
            # simulator rounds every shift's cost to 4 decimals (up to 0.00005 each, about 500
            # shifts in a store-month: 0.025 at the very worst, usually under 0.002) and the
            # month to cents; store_ops sums unrounded cost and rounds the month. 0.05 passes
            # that noise and fails any missing, extra or mispriced shift (a shift is dollars).
            "SELECT COALESCE(MAX(ABS(COALESCE(s.amount, 0) - COALESCE(l.labour_cost, 0))), 0) "
            f"FROM (SELECT store_id, expense_month AS month, SUM(amount) AS amount FROM {expenses} "
            "WHERE category = 'STAFF' GROUP BY store_id, expense_month) AS s "
            f"FULL OUTER JOIN (SELECT store_id, month, ROUND(SUM(labour_cost), 2) AS labour_cost "
            f"FROM {labour} GROUP BY store_id, month) AS l "
            "ON l.store_id = s.store_id AND l.month = s.month",
            expect_at_most(0.05),
            "store_ops labour cost = the source STAFF expense per store and month (rounding "
            "only, 0.05 tolerance)",
        ),
    ]
    return checks


def cmd_quality_checks(args, project: Path) -> None:
    from platform_common.job_entrypoint import spark_session
    from platform_common.quality import assert_all_passed, format_report, run_checks

    spark = spark_session()
    checks = build_checks(args.catalog, args.silver_schema, args.gold_schema)
    results = run_checks(checks, lambda sql: [tuple(row) for row in spark.sql(sql).collect()])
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
