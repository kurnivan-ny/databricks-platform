"""Job entry point of the crm bundle (shared commands: platform_common.job_entrypoint).

    python entrypoint.py <command> --catalog dev [options]

Shared commands (ingest, build-tables, data-quality, publish-metric-views) live in
``platform_common.job_entrypoint``. This file only finds the code and adds the commands
that belong to crm:

  quality-checks        facts not empty, gold reconciles with silver and the sales facts

The same file runs locally (repo checkout) and in a serverless job, where the bundle
syncs ``projects/crm`` and ``shared/python`` under ``${workspace.file_path}``.
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT = "crm"
PROJECT_REL = Path("projects") / PROJECT
# The derived tier (net points of the last 12 months against the programme thresholds) may
# differ from the source tier for a few members (timing of the monthly re-rating); more than
# this share means the rule in fct_crm_customer_month no longer matches the source.
MAX_TIER_MISMATCH_SHARE = 0.25
TOLERANCE = 0.01  # money and point sums: cents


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


def build_checks(
    catalog: str, silver_schema: str, gold_schema: str, semantic_schema: str = "semantic"
) -> list:
    """Integration checks: every fact has rows and adds up to its silver or sales source."""
    from platform_common.identifiers import qualified_name
    from platform_common.quality import Check, expect_at_most, expect_positive, expect_zero

    silver = lambda t: qualified_name(catalog, silver_schema, t)  # noqa: E731
    gold = lambda t: qualified_name(catalog, gold_schema, t)  # noqa: E731
    semantic = lambda t: qualified_name(catalog, semantic_schema, t)  # noqa: E731
    members, stores = gold("fct_crm_customer_month"), gold("fct_crm_store_month")
    campaigns, service = gold("fct_crm_campaign"), gold("fct_crm_service_month")
    nps, rfm = gold("fct_crm_nps_month"), gold("fct_crm_member_rfm_month")
    vouchers, redemptions = gold("fct_crm_voucher_month"), silver("crm_voucher_redemptions")
    gap = lambda a, b: f"SELECT ABS(({a}) - ({b}))"  # noqa: E731

    checks = [
        Check(f"{name}_not_empty", f"SELECT COUNT(*) FROM {gold(name)}", expect_positive())
        for name in (
            "dim_customer",
            "fct_crm_customer_month",
            "fct_crm_store_month",
            "fct_crm_campaign",
            "fct_crm_campaign_month",
            "fct_crm_service_month",
            "fct_crm_nps_month",
            "fct_crm_member_rfm_month",
        )
    ]
    checks += [
        Check(
            "member_sales_equal_sales_fact",
            gap(
                f"SELECT SUM(net_sales) FROM {members}",
                f"SELECT SUM(net_sales) FROM {gold('fct_sales_member_txn')}",
            ),
            expect_at_most(TOLERANCE),
            "member net sales per member-month = member receipts of the sales project",
        ),
        Check(
            "member_visits_equal_sales_fact",
            gap(
                f"SELECT SUM(visits) FROM {members}",
                f"SELECT SUM(visits) FROM {gold('fct_sales_member_txn')}",
            ),
            expect_zero(),
        ),
        Check(
            "store_month_member_sales_equal_member_months",
            gap(
                f"SELECT SUM(member_net_sales) FROM {stores}",
                f"SELECT SUM(net_sales) FROM {members}",
            ),
            expect_at_most(TOLERANCE),
        ),
        Check(
            "store_month_total_equals_sales_fact",
            gap(
                f"SELECT SUM(total_net_sales) FROM {stores}",
                f"SELECT SUM(net_sales) FROM {gold('fct_sales_store_day')}",
            ),
            expect_at_most(TOLERANCE),
            "total net sales = the sales project's number",
        ),
        Check(
            "points_balance_equals_ledger",
            gap(
                f"SELECT SUM(points_balance_end) FROM {members} WHERE is_current_month",
                f"SELECT SUM(points) FROM {silver('crm_loyalty_ledger')}",
            ),
            expect_zero(),
            "outstanding points at the latest month = sum of the ledger",
        ),
        Check(
            "points_earned_equal_ledger",
            gap(
                f"SELECT SUM(points_earned) FROM {members}",
                f"SELECT SUM(points) FROM {silver('crm_loyalty_ledger')} WHERE entry_type = 'EARN'",
            ),
            expect_zero(),
        ),
        Check(
            "campaign_contacted_equals_responses",
            gap(
                f"SELECT SUM(contacted) FROM {campaigns}",
                f"SELECT COUNT(*) FROM {silver('crm_campaign_responses')}",
            ),
            expect_zero(),
        ),
        Check(
            "campaign_month_equals_campaign",
            gap(
                f"SELECT SUM(contacted) FROM {gold('fct_crm_campaign_month')}",
                f"SELECT SUM(contacted) FROM {campaigns}",
            ),
            expect_zero(),
        ),
        Check(
            "campaign_cost_allocated_equals_cost",
            gap(
                f"SELECT SUM(cost_allocated) FROM {campaigns}",
                f"SELECT SUM(cost) FROM {silver('crm_campaigns')}",
            ),
            expect_at_most(TOLERANCE),
        ),
        Check(
            "tickets_equal_silver",
            gap(
                f"SELECT SUM(tickets) FROM {service}",
                f"SELECT COUNT(*) FROM {silver('crm_service_tickets')}",
            ),
            expect_zero(),
        ),
        Check(
            "csat_ratings_equal_silver",
            gap(
                f"SELECT SUM(rated_tickets) FROM {service}",
                f"SELECT COUNT(csat) FROM {silver('crm_service_tickets')}",
            ),
            expect_zero(),
        ),
        Check(
            "nps_responses_equal_silver",
            gap(
                f"SELECT SUM(responses) FROM {nps}",
                f"SELECT COUNT(*) FROM {silver('crm_nps_responses')}",
            ),
            expect_zero(),
            "NPS answers per store-month add up to the silver survey answers",
        ),
        Check(
            "rfm_buyers_equal_member_months",
            gap(
                f"SELECT SUM(is_buyer) FROM {rfm}",
                f"SELECT COUNT(*) FROM {members} WHERE is_member = 1 AND visits > 0",
            ),
            expect_zero(),
            "member-months with a purchase in the RFM fact = member-months with visits",
        ),
        Check(
            "rfm_interval_count_within_visits",
            f"SELECT GREATEST(SUM(interval_count) - SUM(visits), 0) FROM {rfm}",
            expect_zero(),
            "an interval needs a purchase day, so intervals never exceed visits",
        ),
        Check(
            "campaign_acquired_within_responded",
            f"SELECT COUNT(*) FROM {campaigns} WHERE acquired > responded",
            expect_zero(),
        ),
        Check(
            "derived_tier_matches_source_tier",
            f"SELECT AVG(CASE WHEN m.tier <> c.tier THEN 1.0 ELSE 0.0 END) FROM {members} m "
            f"JOIN {gold('dim_customer')} c ON c.customer_id = m.customer_id AND c.is_current "
            "WHERE m.is_current_month AND m.is_member = 1",
            expect_at_most(MAX_TIER_MISMATCH_SHARE),
            "share of members whose derived tier differs from the source tier today",
        ),
        Check(
            "metric_view_member_sales_matches_gold",
            gap(
                f"SELECT MEASURE(member_net_sales) FROM {semantic('crm_member_metrics')}",
                f"SELECT SUM(net_sales) FROM {members}",
            ),
            expect_at_most(TOLERANCE),
        ),
        Check(
            "metric_view_nps_responses_match_gold",
            gap(
                f"SELECT MEASURE(nps_responses) FROM {semantic('crm_nps_metrics')}",
                f"SELECT SUM(responses) FROM {nps}",
            ),
            expect_zero(),
        ),
        Check(
            "metric_view_rfm_buyers_match_gold",
            gap(
                f"SELECT MEASURE(active_buyers) FROM {semantic('crm_rfm_metrics')}",
                f"SELECT SUM(is_buyer) FROM {rfm}",
            ),
            expect_zero(),
        ),
        # O2O vouchers (forward-only: the tables may be empty, so these only compare totals)
        Check(
            "vouchers_equal_silver",
            gap(
                f"SELECT COALESCE(SUM(vouchers), 0) FROM {vouchers}",
                f"SELECT COUNT(*) FROM {silver('crm_vouchers')}",
            ),
            expect_zero(),
            "vouchers per month and campaign add up to the silver vouchers",
        ),
        Check(
            "voucher_discount_equals_redemptions",
            gap(
                f"SELECT COALESCE(SUM(discount_cost), 0) FROM {vouchers}",
                f"SELECT COALESCE(SUM(r.discount_amount), 0) FROM {redemptions} AS r "
                f"JOIN {silver('crm_vouchers')} AS v ON v.voucher_id = r.voucher_id",
            ),
            expect_at_most(TOLERANCE),
            "voucher discount cost = the discount of the redemptions",
        ),
        Check(
            "voucher_discount_within_receipt_discount",
            f"SELECT COUNT(*) FROM {redemptions} AS r "
            f"JOIN {gold('fct_sales_member_txn')} AS t ON t.txn_id = r.txn_id "
            "WHERE r.discount_amount > t.discounts + 0.005",
            expect_zero(),
            "a voucher discount is part of the discount of the receipt it was used on",
        ),
        Check(
            "metric_view_vouchers_match_gold",
            gap(
                f"SELECT COALESCE(MEASURE(vouchers_issued), 0) "
                f"FROM {semantic('crm_voucher_metrics')}",
                f"SELECT COALESCE(SUM(vouchers), 0) FROM {vouchers}",
            ),
            expect_zero(),
        ),
        Check(
            "metric_view_tickets_match_gold",
            gap(
                f"SELECT MEASURE(tickets) FROM {semantic('crm_service_metrics')}",
                f"SELECT SUM(tickets) FROM {service}",
            ),
            expect_zero(),
        ),
    ]
    return checks


def cmd_quality_checks(args, project: Path) -> None:
    from platform_common.job_entrypoint import spark_session
    from platform_common.quality import assert_all_passed, format_report, run_checks

    spark = spark_session()
    results = run_checks(
        build_checks(args.catalog, args.silver_schema, args.gold_schema, args.semantic_schema),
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
