"""Job entry point of the merchandising bundle (shared commands: platform_common.job_entrypoint).

    python entrypoint.py <command> --catalog dev [options]

Shared commands (ingest, build-tables, data-quality, publish-metric-views) live in
``platform_common.job_entrypoint``. This file only finds the code and adds the commands
that belong to merchandising:

  quality-checks        fail on empty facts; reconcile with sales gold (gross, net, cogs, promo),
                        with the silver rafaksi claims, and (phase 13.4) the product, vendor, OTB
                        and competitor facts with their sources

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
    rafaksi_item = qualified_name(catalog, gold, "fct_merchandising_rafaksi_item")
    rafaksi_month = qualified_name(catalog, gold, "fct_merchandising_rafaksi_month")
    claim_fact = qualified_name(catalog, gold, "fct_merchandising_supplier_claim")
    claims = qualified_name(catalog, silver, "merchandising_supplier_claims")
    product_month = qualified_name(catalog, gold, "fct_merchandising_product_month")
    category_month = qualified_name(catalog, gold, "fct_merchandising_category_month")
    competitor_week = qualified_name(catalog, gold, "fct_merchandising_competitor_week")
    vendor_month = qualified_name(catalog, gold, "fct_merchandising_vendor_month")
    competitor_prices = qualified_name(catalog, silver, "merchandising_competitor_prices")
    otb_plan = qualified_name(catalog, silver, "merchandising_otb_plan")
    income = qualified_name(catalog, silver, "merchandising_supplier_income")
    inbound = qualified_name(catalog, gold, "fct_scm_inbound_day")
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
        Check("rafaksi_items_not_empty", f"SELECT COUNT(*) FROM {rafaksi_item}", expect_positive()),
        Check("supplier_claims_not_empty", f"SELECT COUNT(*) FROM {claim_fact}", expect_positive()),
        Check(
            "rafaksi_claims_equal_silver",
            # claimed, approved and settled amounts in the monthly fact = the claims in silver
            f"SELECT ABS((SELECT SUM(claimed_amount) FROM {rafaksi_month})"
            f" - (SELECT SUM(claimed_amount) FROM {claims}))"
            f" + ABS((SELECT SUM(approved_amount) FROM {rafaksi_month})"
            f" - (SELECT SUM(COALESCE(approved_amount, 0)) FROM {claims}))"
            f" + ABS((SELECT SUM(settled_amount) FROM {rafaksi_month})"
            f" - (SELECT SUM(COALESCE(settled_amount, 0)) FROM {claims}))"
            f" + ABS((SELECT SUM(claims) FROM {rafaksi_month}) - (SELECT COUNT(*) FROM {claims}))",
            expect_at_most(0.01),
            "claimed, approved, settled and claim count here = the claims in silver",
        ),
        Check(
            "rafaksi_claim_fact_equals_silver",
            f"SELECT ABS((SELECT SUM(claimed_amount) FROM {claim_fact})"
            f" - (SELECT SUM(claimed_amount) FROM {claims}))"
            f" + ABS((SELECT SUM(settled_amount) FROM {claim_fact})"
            f" - (SELECT SUM(COALESCE(settled_amount, 0)) FROM {claims}))"
            f" + ABS((SELECT COUNT(*) FROM {claim_fact}) - (SELECT COUNT(*) FROM {claims}))",
            expect_at_most(0.01),
            "one claim row per silver claim with the same claimed and settled amounts",
        ),
        Check(
            "rafaksi_promo_entitlement_includes_promo_funding",
            # the store part of the promotion entitlement is the promotion funding of the
            # promotion fact (promo discounts x funding share): reused, not recomputed
            f"SELECT ABS((SELECT SUM(entitlement_amount - online_entitlement_amount)"
            f" FROM {rafaksi_item} WHERE claim_type = 'PROMO')"
            f" - (SELECT SUM(promo_funding) FROM {promo_day}))",
            expect_at_most(0.01),
            "PROMO entitlement of stores = promo_funding of fct_merchandising_promo_product_day",
        ),
        Check(
            "rafaksi_promo_adjustment_equals_sales_gold",
            # every promoted sale (stores and online) lies on a calendar promotion
            f"SELECT ABS((SELECT SUM(adjustment_amount) FROM {rafaksi_item}"
            f" WHERE claim_type = 'PROMO')"
            f" - (SELECT SUM(promo_discounts) FROM {sales_fact}))",
            expect_at_most(0.01),
            "promotion discounts here = promo_discounts in fct_sales_product_day (all channels)",
        ),
        Check(
            "product_months_not_empty", f"SELECT COUNT(*) FROM {product_month}", expect_positive()
        ),
        Check("vendor_months_not_empty", f"SELECT COUNT(*) FROM {vendor_month}", expect_positive()),
        Check(
            "category_months_not_empty", f"SELECT COUNT(*) FROM {category_month}", expect_positive()
        ),
        Check(
            "competitor_weeks_not_empty",
            f"SELECT COUNT(*) FROM {competitor_week}",
            expect_positive(),
        ),
        Check(
            "product_month_equals_sales_day",
            # the product-month fact is a roll-up of the sales-day fact: units, net sales, cogs
            f"SELECT ABS((SELECT SUM(units_sold) FROM {product_month})"
            f" - (SELECT SUM(units_sold) FROM {sales_day}))"
            f" + ABS((SELECT SUM(net_sales) FROM {product_month})"
            f" - (SELECT SUM(net_sales) FROM {sales_day}))"
            f" + ABS((SELECT SUM(cogs) FROM {product_month})"
            f" - (SELECT SUM(cogs) FROM {sales_day}))",
            expect_at_most(0.01),
            "units, net sales and cogs per product and month = the sales-day fact",
        ),
        Check(
            "vendor_sales_equal_product_month",
            f"SELECT ABS((SELECT SUM(net_sales) FROM {vendor_month})"
            f" - (SELECT SUM(net_sales) FROM {product_month} WHERE supplier_id IS NOT NULL))"
            f" + ABS((SELECT SUM(cogs) FROM {vendor_month})"
            f" - (SELECT SUM(cogs) FROM {product_month} WHERE supplier_id IS NOT NULL))",
            expect_at_most(0.01),
            "vendor sales and cogs = the product-month fact (products with a supplier)",
        ),
        Check(
            "vendor_delivery_equals_scm_gold",
            f"SELECT ABS((SELECT SUM(received_qty) FROM {vendor_month})"
            f" - (SELECT SUM(received_qty) FROM {inbound}))"
            f" + ABS((SELECT SUM(closed_lines) FROM {vendor_month})"
            f" - (SELECT SUM(closed_lines) FROM {inbound}))",
            expect_at_most(0.01),
            "received quantity and closed PO lines per vendor = fct_scm_inbound_day",
        ),
        Check(
            "vendor_back_margin_equals_income_plus_rafaksi",
            # no double counting: back margin = supplier income (silver, never rafaksi) + the
            # settled rafaksi of the rafaksi fact, each read once
            f"SELECT ABS((SELECT SUM(back_margin_amount) FROM {vendor_month})"
            f" - (SELECT SUM(amount) FROM {income})"
            f" - (SELECT SUM(settled_amount) FROM {rafaksi_month}))"
            f" + ABS((SELECT SUM(income_amount) FROM {vendor_month})"
            f" - (SELECT SUM(amount) FROM {income}))",
            expect_at_most(0.01),
            "back margin = silver supplier income + settled rafaksi (rafaksi fact)",
        ),
        Check(
            "otb_budget_equals_plan",
            f"SELECT ABS((SELECT SUM(otb_budget_cost) FROM {category_month})"
            f" - (SELECT SUM(otb_budget_cost) FROM {otb_plan}))",
            expect_at_most(0.01),
            "open-to-buy budget per category and month = the silver plan",
        ),
        Check(
            "competitor_rows_equal_silver",
            f"SELECT (SELECT COUNT(*) FROM {competitor_week})"
            f" - (SELECT COUNT(*) FROM {competitor_prices})",
            expect_zero(),
            "one row per silver price check",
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
