"""Job entry point of the merchandising bundle (shared commands: platform_common.job_entrypoint).

    python entrypoint.py <command> --catalog dev [options]

Shared commands (ingest, build-tables, data-quality, publish-metric-views) live in
``platform_common.job_entrypoint``. This file only finds the code and adds the commands
that belong to merchandising:

  quality-checks        fail on empty facts; reconcile with sales gold (gross, net, cogs, promo)

The same file runs locally (repo checkout) and in a serverless job, where the bundle
syncs ``projects/merchandising`` and ``shared/python`` under ``${workspace.file_path}``.
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT = "merchandising"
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


def merchandising_checks(catalog: str, silver: str, gold: str) -> list:
    """The reconciliation checks, as data so the unit tests can read the SQL."""
    from platform_common.identifiers import qualified_name
    from platform_common.quality import Check, expect_at_most, expect_positive, expect_zero

    sales_day = qualified_name(catalog, gold, "fct_merchandising_sales_day")
    promo_day = qualified_name(catalog, gold, "fct_merchandising_promo_product_day")
    prices = qualified_name(catalog, gold, "fct_merchandising_price_change")
    range_month = qualified_name(catalog, gold, "fct_merchandising_assortment_month")
    sales_fact = qualified_name(catalog, gold, "fct_sales_product_day")
    price_history = qualified_name(catalog, silver, "merchandising_price_history")
    return [
        Check("sales_day_not_empty", f"SELECT COUNT(*) FROM {sales_day}", expect_positive()),
        Check("promo_days_not_empty", f"SELECT COUNT(*) FROM {promo_day}", expect_positive()),
        Check("price_changes_not_empty", f"SELECT COUNT(*) FROM {prices}", expect_positive()),
        Check("assortment_not_empty", f"SELECT COUNT(*) FROM {range_month}", expect_positive()),
        Check(
            "sales_measures_equal_sales_gold",
            # gross sales, net sales and cogs here = the STORE rows of the sales project's fact
            f"SELECT ABS((SELECT SUM(gross_sales) FROM {sales_day})"
            f" - (SELECT SUM(gross_sales) FROM {sales_fact} WHERE channel = 'STORE'))"
            f" + ABS((SELECT SUM(net_sales) FROM {sales_day})"
            f" - (SELECT SUM(net_sales) FROM {sales_fact} WHERE channel = 'STORE'))"
            f" + ABS((SELECT SUM(cogs) FROM {sales_day})"
            f" - (SELECT SUM(cogs) FROM {sales_fact} WHERE channel = 'STORE'))",
            expect_at_most(0.01),
            "gross, net sales and cogs here = the sales project's STORE rows",
        ),
        Check(
            "promo_sales_equal_sales_gold",
            # promotion net sales in the sales-day fact = the promoted part of the sales gold
            f"SELECT ABS((SELECT SUM(promo_net_sales) FROM {sales_day})"
            f" - (SELECT SUM(promo_gross_sales - promo_discounts) FROM {sales_fact}"
            " WHERE channel = 'STORE'))",
            expect_at_most(0.01),
            "promo net sales here = promo sales in fct_sales_product_day (STORE rows)",
        ),
        Check(
            "promo_fact_equals_promo_sales",
            # the promotion fact re-cuts the promotion sales by calendar promotion: every
            # promoted sale must lie on a day of a promotion that covers the store and product
            f"SELECT ABS((SELECT SUM(promo_net_sales) FROM {promo_day})"
            f" - (SELECT SUM(promo_gross_sales - promo_discounts) FROM {sales_fact}"
            " WHERE channel = 'STORE'))",
            expect_at_most(0.01),
            "every promotion sale in the sales gold lies on a day of a calendar promotion",
        ),
        Check(
            "price_changes_equal_source_rows",
            f"SELECT (SELECT COUNT(*) FROM {prices}) - (SELECT COUNT(*) FROM {price_history})",
            expect_zero(),
            "one price-change row per price history row",
        ),
    ]


def cmd_quality_checks(args, project: Path) -> None:
    from platform_common.job_entrypoint import spark_session
    from platform_common.quality import assert_all_passed, format_report, run_checks

    checks = merchandising_checks(args.catalog, args.silver_schema, args.gold_schema)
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
