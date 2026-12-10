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


def cmd_quality_checks(args, project: Path) -> None:
    from platform_common.identifiers import qualified_name
    from platform_common.job_entrypoint import spark_session
    from platform_common.quality import (
        Check,
        assert_all_passed,
        expect_at_most,
        expect_positive,
        format_report,
        run_checks,
    )

    gold = qualified_name(args.catalog, args.gold_schema, "fct_finance_store_month")
    sales = qualified_name(args.catalog, args.gold_schema, "fct_sales_store_month")
    expenses = qualified_name(args.catalog, args.silver_schema, "finance_store_expenses")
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
            "opex_equals_booked_expenses",
            # only months the P&L covers (expenses exist for every trading month)
            f"SELECT ABS((SELECT SUM(opex) FROM {gold}) - (SELECT SUM(e.amount) FROM {expenses} e "
            f"WHERE EXISTS (SELECT 1 FROM {gold} g WHERE g.store_id = e.store_id "
            "AND g.month = e.expense_month)))",
            expect_at_most(0.01),
            "P&L operating expenses = expenses booked in the source",
        ),
    ]
    spark = spark_session()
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
