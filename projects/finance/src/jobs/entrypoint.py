"""Job entry point of the finance bundle (shared commands: platform_common.job_entrypoint).

    python entrypoint.py <command> --catalog dev [options]

Shared commands (ingest, build-tables, data-quality, publish-metric-views) live in
``platform_common.job_entrypoint``. This file only finds the code and adds the commands
that belong to finance:

  quality-checks        reconcile revenue with the sales project, and expenses, budget,
                        capex and working capital with their sources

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
    checks += _loss_and_company_checks(catalog, gold_schema, gold)
    checks += _phase138_checks(catalog, silver_schema, gold_schema, gold)
    return checks


def _loss_and_company_checks(catalog: str, gold_schema: str, store_pnl: str) -> list:
    """Phase 12.4: inventory losses, DC scrap and rafaksi received against their source facts,
    and the company P&L against the store P&L."""
    from platform_common.identifiers import qualified_name
    from platform_common.quality import Check, expect_at_most, expect_positive

    company = qualified_name(catalog, gold_schema, "fct_finance_company_month")
    loss = qualified_name(catalog, gold_schema, "fct_inventory_loss_day")
    dc = qualified_name(catalog, gold_schema, "fct_inventory_dc_stock_day")
    claims = qualified_name(catalog, gold_schema, "fct_merchandising_supplier_claim")
    # inventory cost columns are exact to the cent, so sums reconcile to the cent
    return [
        Check("company_pnl_not_empty", f"SELECT COUNT(*) FROM {company}", expect_positive()),
        Check(
            "store_losses_equal_inventory_gold",
            # one join on the store-months the P&L has (a correlated EXISTS repeated per
            # type failed to compile in Photon on PROD)
            "SELECT ABS(p.shrink - l.shrink) + ABS(p.damage - l.damage) + ABS(p.scrap - l.scrap) "
            "FROM (SELECT SUM(shrink_cost) AS shrink, SUM(damage_cost) AS damage, "
            f"SUM(scrap_cost) AS scrap FROM {store_pnl}) AS p CROSS JOIN "
            "(SELECT SUM(l.shrink_cost) AS shrink, SUM(l.damage_cost) AS damage, "
            f"SUM(l.scrap_cost) AS scrap FROM {loss} AS l JOIN "
            f"(SELECT DISTINCT store_id, month FROM {store_pnl}) AS g "
            "ON g.store_id = l.store_id AND g.month = l.month) AS l",
            expect_at_most(0.01),
            "P&L shrink, damage and scrap cost = inventory fct_inventory_loss_day, per type",
        ),
        Check(
            "company_losses_equal_all_inventory_store_losses",
            # store P&L losses plus the pre-opening losses (store-months without sales) are
            # every shrink, damage and scrap cost of the inventory fact: nothing is dropped
            f"SELECT ABS((SELECT SUM(store_loss_cost + preopening_loss_cost) FROM {company})"
            f" - (SELECT SUM(shrink_cost + damage_cost + scrap_cost) FROM {loss}))",
            expect_at_most(0.01),
            "company store losses + pre-opening losses = all of fct_inventory_loss_day",
        ),
        Check(
            "dc_scrap_equals_inventory_gold",
            f"SELECT ABS((SELECT SUM(dc_scrap_cost) FROM {company})"
            f" - (SELECT SUM(scrap_cost) FROM {dc}))",
            expect_at_most(0.01),
            "company DC scrap cost = inventory fct_inventory_dc_stock_day",
        ),
        Check(
            "rafaksi_received_equals_merchandising_claims",
            f"SELECT ABS((SELECT SUM(rafaksi_received) FROM {company})"
            f" - (SELECT COALESCE(SUM(settled_amount), 0) FROM {claims}"
            " WHERE settled_month IS NOT NULL))",
            expect_at_most(0.01),
            "company rafaksi received = settled amount of merchandising's supplier claim fact",
        ),
        Check(
            "company_totals_equal_store_pnl",
            f"SELECT ABS((SELECT SUM(net_sales) FROM {company})"
            f" - (SELECT SUM(net_sales) FROM {store_pnl}))"
            f" + ABS((SELECT SUM(cogs) FROM {company}) - (SELECT SUM(cogs) FROM {store_pnl}))"
            f" + ABS((SELECT SUM(store_loss_cost) FROM {company})"
            f" - (SELECT SUM(inventory_loss_cost) FROM {store_pnl}))"
            f" + ABS((SELECT SUM(opex) FROM {company}) - (SELECT SUM(opex) FROM {store_pnl}))"
            f" + ABS((SELECT SUM(store_operating_profit) FROM {company})"
            f" - (SELECT SUM(operating_profit_after_losses) FROM {store_pnl}))",
            expect_at_most(0.05),
            "company net sales, COGS, store losses, opex and store profit = the store P&L sums",
        ),
    ]


def _phase138_checks(catalog: str, silver_schema: str, gold_schema: str, store_pnl: str) -> list:
    """Phase 13.8: depreciation, budget, forecast, payback, working capital and DC labour cost
    against the facts and tables they come from."""
    from platform_common.identifiers import qualified_name
    from platform_common.quality import Check, expect_at_most, expect_positive

    budget = qualified_name(catalog, gold_schema, "fct_finance_opex_budget_month")
    payback = qualified_name(catalog, gold_schema, "fct_finance_store_payback")
    forecast = qualified_name(catalog, gold_schema, "fct_finance_forecast_month")
    wc = qualified_name(catalog, gold_schema, "fct_finance_working_capital_month")
    company = qualified_name(catalog, gold_schema, "fct_finance_company_month")
    dep = qualified_name(catalog, silver_schema, "finance_depreciation")
    capex = qualified_name(catalog, silver_schema, "finance_store_capex")
    opex_budget = qualified_name(catalog, silver_schema, "finance_opex_budget")
    scm = qualified_name(catalog, gold_schema, "fct_scm_productivity_day")
    dc_stock = qualified_name(catalog, gold_schema, "fct_inventory_dc_stock_day")
    gift = qualified_name(catalog, gold_schema, "fct_sales_giftcard_day")
    return [
        Check("budget_fact_not_empty", f"SELECT COUNT(*) FROM {budget}", expect_positive()),
        Check(
            "depreciation_equals_booked_charges",
            f"SELECT ABS((SELECT SUM(depreciation) FROM {store_pnl})"
            f" - (SELECT COALESCE(SUM(d.amount), 0) FROM {dep} AS d JOIN "
            f"(SELECT DISTINCT store_id, month FROM {store_pnl}) AS g "
            "ON g.store_id = d.store_id AND g.month = d.depreciation_month))",
            expect_at_most(0.01),
            "P&L depreciation = the booked charges of the months the P&L covers",
        ),
        Check(
            "budget_actual_equals_store_pnl",
            f"SELECT ABS((SELECT SUM(actual_cost) FROM {budget})"
            f" - (SELECT SUM(opex) FROM {store_pnl}))",
            expect_at_most(0.05),
            "budget fact actual expenses = the store P&L operating expenses",
        ),
        Check(
            "budget_equals_source_budget",
            f"SELECT ABS((SELECT COALESCE(SUM(budget_cost), 0) FROM {budget})"
            f" - (SELECT COALESCE(SUM(b.budget_amount), 0) FROM {opex_budget} AS b JOIN "
            f"(SELECT DISTINCT store_id, month FROM {store_pnl}) AS g "
            "ON g.store_id = b.store_id AND g.month = b.budget_month))",
            expect_at_most(0.01),
            "budget fact budget = finance.opex_budget for the months the P&L covers",
        ),
        Check(
            "payback_capex_equals_source_capex",
            f"SELECT ABS((SELECT COALESCE(SUM(capex_total), 0) FROM {payback})"
            f" - (SELECT COALESCE(SUM(c.amount), 0) FROM {capex} AS c JOIN {payback} AS p "
            "ON p.store_id = c.store_id WHERE c.capex_date <= last_day(p.as_of_month)))",
            expect_at_most(0.01),
            "payback capex = finance.store_capex up to the as-of month, for the stores listed",
        ),
        Check(
            "forecast_actuals_equal_store_pnl",
            f"SELECT ABS((SELECT COALESCE(SUM(net_sales_actual), 0) FROM {forecast})"
            f" - (SELECT COALESCE(SUM(net_sales), 0) FROM {store_pnl} WHERE NOT is_current_month))",
            expect_at_most(0.05),
            "forecast fact actuals = net sales of the closed months of the store P&L",
        ),
        Check(
            "dc_labour_equals_scm_gold",
            f"SELECT ABS((SELECT SUM(dc_manpower_cost) FROM {company})"
            f" - (SELECT SUM(m.manpower_cost) FROM {scm} AS m "
            f"WHERE m.month IN (SELECT month FROM {company})))",
            expect_at_most(0.01),
            "company DC labour cost = scm fct_scm_productivity_day, months of the company P&L",
        ),
        Check(
            "working_capital_dc_stock_equals_inventory_gold",
            f"SELECT ABS((SELECT stock_value_dc FROM {wc} WHERE is_current_month)"
            f" - (SELECT SUM(stock_value) FROM {dc_stock} "
            f"WHERE business_date = (SELECT MAX(business_date) FROM {dc_stock})))",
            expect_at_most(0.01),
            "running-month DC stock value = the latest day of inventory fct_inventory_dc_stock_day",
        ),
        Check(
            "working_capital_gift_cards_equal_sales_gold",
            f"SELECT ABS((SELECT gift_card_liability FROM {wc} WHERE is_current_month)"
            f" - (SELECT SUM(closing_balance) FROM {gift} WHERE business_date = "
            f"(SELECT MAX(business_date) FROM {gift} WHERE business_date <= "
            f"(SELECT MAX(business_date) FROM {dc_stock}))))",
            expect_at_most(0.01),
            "running-month gift card liability = sales fct_sales_giftcard_day balance at the last "
            "gift card day up to the latest stock day",
        ),
    ]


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
