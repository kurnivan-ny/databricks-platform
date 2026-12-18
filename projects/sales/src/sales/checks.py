"""Integration quality checks for the sales project (run as the last job task).

Besides row-count and integrity checks, the KPI checks recompute every KPI in Python
(sales.kpis) from the gold base measures and compare the results with what the
Unity Catalog metric views return. Metric-view formulas and the documented definitions
therefore cannot drift apart unnoticed.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

from platform_common.identifiers import qualified_name
from platform_common.quality import (
    Check,
    Row,
    close_enough,
    expect_at_most,
    expect_positive,
    expect_zero,
    to_float,
)

from sales import kpis

KPI_COLUMNS = (
    "net_sales",
    "gross_margin_pct",
    "sales_per_m2",
    "conversion_rate",
    "atv",
    "upt",
    "asp",
    "return_rate",
    "discount_rate",
)
MAX_QUARANTINE_SHARE = 0.01  # rejected lines must stay below 1% of valid lines


def _base(row: Sequence[object], offset: int) -> kpis.BaseMeasures:
    values = [to_float(v) or 0.0 for v in row[offset : offset + 8]]
    return kpis.BaseMeasures(*values)


def evaluate_store_kpis(rows: list[Row]) -> tuple[bool, str]:
    """Rows: store_id, month, open_date, is_comparable, 8 base measures, then the
    metric-view KPI values in KPI_COLUMNS order."""
    if not rows:
        return False, "no store-month rows returned"
    mismatches = []
    for row in rows:
        store_id, month, open_date, flag = row[0], row[1], row[2], row[3]
        expected = kpis.compute_kpis(_base(row, 4))
        actual = dict(zip(KPI_COLUMNS, (to_float(v) for v in row[12:]), strict=True))
        for kpi in KPI_COLUMNS:
            if not close_enough(expected[kpi], actual[kpi]):
                mismatches.append(
                    f"{store_id} {month} {kpi}: view={actual[kpi]} ref={expected[kpi]}"
                )
        if bool(flag) != kpis.is_comparable(_as_date(open_date), _as_date(month)):
            mismatches.append(f"{store_id} {month} is_comparable={flag} disagrees with reference")
    detail = f"{len(rows)} store-months compared"
    if mismatches:
        return False, f"{detail}; {len(mismatches)} mismatch(es): " + "; ".join(mismatches[:5])
    return True, detail


def evaluate_sssg(rows: list[Row]) -> tuple[bool, str]:
    """Rows: month, store_id, open_date, net_sales, net_sales_py, metric-view SSSG."""
    by_month: dict[object, list[kpis.StoreMonth]] = defaultdict(list)
    reported: dict[object, float | None] = {}
    for month, _store, open_date, net, net_py, view_sssg in rows:
        by_month[month].append(
            kpis.StoreMonth(
                kpis.is_comparable(_as_date(open_date), _as_date(month)),
                to_float(net) or 0.0,
                to_float(net_py),
            )
        )
        reported[month] = to_float(view_sssg)
    mismatches = [
        f"{m}: view={reported[m]} ref={kpis.same_store_sales_growth(group)}"
        for m, group in by_month.items()
        if not close_enough(reported[m], kpis.same_store_sales_growth(group))
    ]
    with_value = sum(v is not None for v in reported.values())
    if mismatches:
        return False, f"{len(mismatches)} month(s) differ: " + "; ".join(mismatches[:5])
    if not with_value:
        return False, "no month has a same-store sales growth value (need 13+ months of data)"
    return True, f"{len(by_month)} months compared, {with_value} with SSSG"


def evaluate_atv_identity(rows: list[Row]) -> tuple[bool, str]:
    """Rows: region, month, atv, upt, asp — ATV must equal UPT x ASP at any grain."""
    bad = [
        r
        for r in rows
        if None not in (to_float(r[2]), to_float(r[3]), to_float(r[4]))
        and not close_enough(to_float(r[2]), to_float(r[3]) * to_float(r[4]))  # type: ignore[operator]
    ]
    if bad:
        return False, f"{len(bad)} region-month(s) where ATV != UPT x ASP, e.g. {bad[0]}"
    return True, f"{len(rows)} region-months satisfy ATV = UPT x ASP"


def _as_date(value: object) -> date:
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


@dataclass(frozen=True)
class RatioSpec:
    """Recompute a metric view's ratio KPIs in Python from the gold base sums (phase 13.2).

    ``bases`` maps the base-measure names of the view (the keys of ``kpis.EXT_KPIS``) to the SQL
    aggregate over the fact; the SQL returns the group columns, the bases, then the view's
    KPI values.
    """

    name: str
    view: str
    fact: str
    group: tuple[str, ...]
    bases: dict[str, str]
    kpis: tuple[str, ...]


RATIO_SPECS = (
    RatioSpec(
        "hourly_kpis_match_python_reference",
        "sales_hourly_metrics",
        "fct_sales_store_hour",
        ("month",),
        {
            "net_sales": "SUM(net_sales)",
            "transactions": "SUM(transactions)",
            "active_hours": "SUM(active_hours)",
            "peak_hour_net_sales": "SUM(peak_net_sales)",
        },
        ("sales_per_hour", "transactions_per_hour", "peak_hour_share"),
    ),
    RatioSpec(
        "basket_kpis_match_python_reference",
        "sales_basket_metrics",
        "fct_sales_basket_month",
        ("month",),
        {
            "basket_receipts": "SUM(receipts)",
            "basket_units": "SUM(units)",
            "basket_sales": "SUM(sales_amount)",
            "category_lines": "SUM(categories_in_baskets)",
            "multi_category_receipts": "SUM(multi_category_receipts)",
            "single_item_receipts": "SUM(single_item_receipts)",
        },
        (
            "items_per_basket",
            "basket_value",
            "categories_per_basket",
            "multi_category_share",
            "single_item_share",
        ),
    ),
    RatioSpec(
        "category_penetration_matches_python_reference",
        "sales_basket_category_metrics",
        "fct_sales_basket_category_month",
        ("month", "category"),
        {
            "receipts_with_category": "SUM(receipts_with_category)",
            "base_receipts": "SUM(receipts_total)",
        },
        ("category_penetration",),
    ),
    RatioSpec(
        "category_pairs_match_python_reference",
        "sales_basket_pair_metrics",
        "fct_sales_basket_pair_month",
        ("month", "category_a", "category_b"),
        {
            "pair_receipts": "SUM(receipts_with_both)",
            "receipts_with_a": "SUM(receipts_with_a)",
            "receipts_with_b": "SUM(receipts_with_b)",
            "pair_base_receipts": "SUM(receipts_total)",
        },
        ("attach_rate", "pair_support", "pair_lift"),
    ),
    RatioSpec(
        "payment_shares_match_python_reference",
        "sales_payment_metrics",
        "fct_sales_payment_day",
        ("month",),
        {
            "payment_sales": "SUM(sale_amount)",
            "cash_sales": "SUM(sale_amount) FILTER (WHERE payment_method = 'CASH')",
            "card_sales": "SUM(sale_amount) FILTER (WHERE payment_method IN ('DEBIT', 'CREDIT'))",
            "qris_sales": "SUM(sale_amount) FILTER (WHERE payment_method = 'QRIS')",
            "ewallet_sales": "SUM(sale_amount) FILTER (WHERE payment_method = 'EWALLET')",
            "gift_card_tender": "SUM(sale_amount) FILTER (WHERE payment_method = 'GIFT_CARD')",
        },
        ("cash_share", "card_share", "qris_share", "ewallet_share", "gift_card_share"),
    ),
    RatioSpec(
        "void_rates_match_python_reference",
        "sales_void_metrics",
        "fct_sales_void_day",
        ("month",),
        {
            "voids": "SUM(voids)",
            "void_receipts": "SUM(receipts)",
            "void_amount": "SUM(void_amount)",
            "void_gross_sales": "SUM(gross_sales)",
        },
        ("void_rate", "void_value_rate"),
    ),
    RatioSpec(
        "web_funnel_matches_python_reference",
        "sales_web_metrics",
        "fct_sales_web_day",
        ("month",),
        {
            "web_sessions": "SUM(sessions)",
            "web_add_to_cart": "SUM(add_to_cart)",
            "web_orders_completed": "SUM(completed_orders)",
        },
        ("online_conversion_rate", "add_to_cart_rate", "cart_to_order_rate"),
    ),
    RatioSpec(
        "online_cancel_rate_matches_python_reference",
        "sales_online_order_metrics",
        "fct_sales_online_day",
        ("month",),
        {
            "cancelled_orders": "SUM(cancelled_orders)",
            "placed_orders": "SUM(placed_orders)",
            "cancelled_out_of_stock": "SUM(cancelled_out_of_stock)",
        },
        ("online_cancel_rate", "out_of_stock_cancel_rate"),
    ),
    RatioSpec(
        "o2o_rates_match_python_reference",
        "sales_o2o_metrics",
        "fct_sales_o2o_day",
        ("month",),
        {
            "boris_returns": "SUM(boris_returns)",
            "courier_returns": "SUM(courier_returns)",
            "uncollected_orders": "SUM(uncollected_orders)",
            "click_collect_pickups": "SUM(click_collect_orders)",
            "store_fulfilled_orders": "SUM(store_fulfilled_orders)",
            "o2o_online_orders": "SUM(online_orders)",
        },
        ("boris_share", "uncollected_rate", "store_fulfilled_share"),
    ),
    RatioSpec(
        "giftcard_rates_match_python_reference",
        "sales_giftcard_metrics",
        "fct_sales_giftcard_day",
        ("month",),
        {
            "gift_card_redeemed": "SUM(redeemed_value)",
            "gift_card_issued": "SUM(issued_value)",
            "gift_card_breakage": "SUM(expired_value)",
        },
        ("gift_card_redemption_rate", "gift_card_breakage_rate"),
    ),
    RatioSpec(
        "calendar_growth_matches_python_reference",
        "sales_calendar_metrics",
        "fct_sales_calendar_day",
        ("month",),
        {
            "net_sales": "SUM(net_sales)",
            "aligned_net_sales": "SUM(net_sales) FILTER (WHERE net_sales_py_aligned IS NOT NULL)",
            "aligned_net_sales_py": "SUM(net_sales_py_aligned)",
            "weekday_net_sales": "SUM(net_sales) FILTER (WHERE net_sales_py_weekday IS NOT NULL)",
            "weekday_net_sales_py": "SUM(net_sales_py_weekday)",
            "comp_store_net_sales": (
                "SUM(net_sales) FILTER (WHERE is_comparable AND net_sales_py_aligned IS NOT NULL)"
            ),
            "comp_store_net_sales_py": ("SUM(net_sales_py_aligned) FILTER (WHERE is_comparable)"),
            "new_store_net_sales": "SUM(net_sales) FILTER (WHERE NOT is_comparable)",
        },
        (
            "aligned_net_sales_yoy",
            "weekday_net_sales_yoy",
            "comp_store_net_sales_yoy",
            "new_store_share",
        ),
    ),
)


def evaluate_ratios(spec: RatioSpec) -> Callable[[list[Row]], tuple[bool, str]]:
    """Rows: group columns, the base sums (spec.bases order), then the view's KPI values."""
    n_group, n_base = len(spec.group), len(spec.bases)

    def evaluate(rows: list[Row]) -> tuple[bool, str]:
        if not rows:
            return False, f"{spec.view}: no rows returned"
        mismatches = []
        for row in rows:
            group = "/".join(str(v)[:10] for v in row[:n_group])
            bases = dict(
                zip(
                    spec.bases,
                    (to_float(v) or 0.0 for v in row[n_group : n_group + n_base]),
                    strict=True,
                )
            )
            shown = (to_float(v) for v in row[n_group + n_base :])
            for kpi, actual in zip(spec.kpis, shown, strict=True):
                expected = kpis.EXT_KPIS[kpi](bases)
                if not close_enough(expected, actual):
                    mismatches.append(f"{group} {kpi}: view={actual} ref={expected}")
        detail = f"{len(rows)} groups x {len(spec.kpis)} KPIs compared"
        if mismatches:
            return False, f"{detail}; {len(mismatches)} mismatch(es): " + "; ".join(mismatches[:5])
        return True, detail

    return evaluate


def ratio_check(spec: RatioSpec, catalog: str, gold_schema: str, semantic_schema: str) -> Check:
    group = ", ".join(spec.group)
    mv_select = ", ".join(f"MEASURE({k}) AS {k}" for k in spec.kpis)
    base_select = ", ".join(f"{expr} AS {name}" for name, expr in spec.bases.items())
    outer_group = ", ".join(f"g.{c}" for c in spec.group)
    outer_bases = ", ".join(f"g.{n}" for n in spec.bases)
    outer_kpis = ", ".join(f"mv.{k}" for k in spec.kpis)
    sql = (
        f"WITH mv AS (SELECT {group}, {mv_select} "
        f"FROM {qualified_name(catalog, semantic_schema, spec.view)} GROUP BY ALL), "
        f"g AS (SELECT {group}, {base_select} "
        f"FROM {qualified_name(catalog, gold_schema, spec.fact)} GROUP BY {group}) "
        f"SELECT {outer_group}, {outer_bases}, {outer_kpis} FROM g JOIN mv USING ({group})"
    )
    return Check(
        spec.name,
        sql,
        evaluate_ratios(spec),
        f"{spec.view}: ratio KPIs = the Python reference over the gold sums",
    )


# Metric view base measure = the same sum over its gold fact (one number per view).
VIEW_TOTALS = (
    ("sales_hourly_metrics", "net_sales", "fct_sales_store_hour", "SUM(net_sales)"),
    ("sales_calendar_metrics", "net_sales", "fct_sales_calendar_day", "SUM(net_sales)"),
    ("sales_basket_metrics", "basket_receipts", "fct_sales_basket_month", "SUM(receipts)"),
    (
        "sales_basket_category_metrics",
        "receipts_with_category",
        "fct_sales_basket_category_month",
        "SUM(receipts_with_category)",
    ),
    (
        "sales_basket_pair_metrics",
        "pair_receipts",
        "fct_sales_basket_pair_month",
        "SUM(receipts_with_both)",
    ),
    ("sales_payment_metrics", "payment_net", "fct_sales_payment_day", "SUM(net_amount)"),
    ("sales_void_metrics", "voids", "fct_sales_void_day", "SUM(voids)"),
    ("sales_void_cashier_metrics", "cashier_voids", "fct_sales_void_cashier_day", "SUM(voids)"),
    ("sales_web_metrics", "web_sessions", "fct_sales_web_day", "SUM(sessions)"),
    ("sales_online_order_metrics", "placed_orders", "fct_sales_online_day", "SUM(placed_orders)"),
    ("sales_o2o_metrics", "o2o_online_orders", "fct_sales_o2o_day", "SUM(online_orders)"),
    ("sales_giftcard_metrics", "gift_card_issued", "fct_sales_giftcard_day", "SUM(issued_value)"),
)
WEB_TOLERANCE = 0.005  # the web funnel is written when the day is over: allow a late day or two


def phase_13_2_checks(
    catalog: str, silver_schema: str, gold_schema: str, semantic_schema: str
) -> list[Check]:
    silver = lambda t: qualified_name(catalog, silver_schema, t)  # noqa: E731
    gold = lambda t: qualified_name(catalog, gold_schema, t)  # noqa: E731
    semantic = lambda t: qualified_name(catalog, semantic_schema, t)  # noqa: E731
    lines = silver("sales_transaction_lines")
    day, hour, o2o = (
        gold("fct_sales_store_day"),
        gold("fct_sales_store_hour"),
        gold("fct_sales_o2o_day"),
    )
    ledger, cancels = silver("sales_gift_card_ledger"), silver("sales_online_cancellations")
    checks = [
        Check(
            "hourly_equals_store_day_totals",
            f"SELECT ABS((SELECT SUM(net_sales) FROM {hour}) "
            f"- (SELECT SUM(net_sales) FROM {day} WHERE channel = 'STORE')) "
            f"+ ABS((SELECT SUM(transactions) FROM {hour}) "
            f"- (SELECT SUM(transactions) FROM {day} WHERE channel = 'STORE')) "
            f"+ ABS((SELECT SUM(units_sold) FROM {hour}) "
            f"- (SELECT SUM(units_sold) FROM {day} WHERE channel = 'STORE'))",
            expect_at_most(0.01),
            "net sales, receipts and units over the hours = the STORE channel of the day fact",
        ),
        Check(
            "payment_mix_equals_net_sales",
            f"SELECT ABS((SELECT SUM(net_amount) FROM {gold('fct_sales_payment_day')}) "
            f"- (SELECT SUM(net_sales) FROM {day})) "
            f"+ ABS((SELECT SUM(receipts) FROM {gold('fct_sales_payment_day')}) "
            f"- (SELECT SUM(transactions) FROM {day}))",
            expect_at_most(0.01),
            "over the payment methods (GIFT_CARD included), sales minus refunds = net sales",
        ),
        Check(
            "gift_card_sales_are_not_receipts",
            f"SELECT COUNT(*) FROM {ledger} AS e "
            f"JOIN {silver('sales_gift_cards')} AS c ON c.card_id = e.card_id "
            f"JOIN (SELECT DISTINCT txn_id FROM {lines} WHERE txn_type = 'SALE') AS r "
            "ON r.txn_id = e.txn_id "
            "WHERE e.entry_type = 'ISSUE' AND c.card_type = 'GIFT_CARD'",
            expect_zero(),
            "a gift card sale never is a sale receipt, so it is never in net sales",
        ),
        Check(
            "giftcard_balance_equals_ledger",
            f"SELECT ABS((SELECT SUM(closing_balance) FROM {gold('fct_sales_giftcard_day')} "
            f"WHERE is_latest) - (SELECT SUM(amount) FROM {ledger})) "
            f"+ ABS((SELECT SUM(issued_value) FROM {gold('fct_sales_giftcard_day')}) "
            f"- (SELECT SUM(amount) FROM {ledger} WHERE entry_type = 'ISSUE')) "
            f"+ ABS((SELECT SUM(redeemed_value) FROM {gold('fct_sales_giftcard_day')}) "
            f"+ (SELECT SUM(amount) FROM {ledger} WHERE entry_type = 'REDEEM')) "
            f"+ ABS((SELECT SUM(expired_value) FROM {gold('fct_sales_giftcard_day')}) "
            f"+ (SELECT SUM(amount) FROM {ledger} WHERE entry_type = 'EXPIRE'))",
            expect_at_most(0.01),
            "outstanding balance, issued, redeemed and expired value = the ledger sums",
        ),
        Check(
            "giftcard_balance_never_negative",
            f"SELECT COUNT(*) FROM (SELECT card_id FROM {ledger} "
            "GROUP BY card_id HAVING SUM(amount) < -0.005)",
            expect_zero(),
            "the balance of a card (the sum of its entries) is never negative",
        ),
        Check(
            "o2o_counts_equal_silver",
            f"SELECT ABS((SELECT SUM(online_orders) FROM {o2o}) "
            f"- (SELECT COUNT(DISTINCT txn_id) FROM {lines} "
            "WHERE channel = 'ONLINE' AND txn_type = 'SALE')) "
            f"+ ABS((SELECT SUM(boris_returns) FROM {o2o}) "
            f"- (SELECT COUNT(DISTINCT txn_id) FROM {lines} WHERE return_channel = 'BORIS')) "
            f"+ ABS((SELECT SUM(uncollected_orders) FROM {o2o}) "
            f"- (SELECT COUNT(DISTINCT txn_id) FROM {lines} "
            "WHERE return_channel = 'NOT_COLLECTED')) "
            f"+ ABS((SELECT SUM(endless_aisle_orders) FROM {o2o}) "
            f"- (SELECT COUNT(DISTINCT txn_id) FROM {lines} "
            "WHERE order_origin = 'ENDLESS_AISLE' AND ordering_store_id IS NOT NULL)) "
            f"+ ABS((SELECT SUM(click_collect_orders) FROM {o2o}) "
            f"- (SELECT SUM(click_collect_transactions) FROM {day}))",
            expect_zero(),
            "online, BORIS, uncollected, endless-aisle and click-and-collect counts = silver",
        ),
        Check(
            "cancelled_orders_never_in_sales",
            f"SELECT COUNT(*) FROM {cancels} AS c "
            f"JOIN (SELECT DISTINCT txn_id FROM {lines}) AS l ON l.txn_id = c.order_id",
            expect_zero(),
            "a cancelled online order is never a receipt, so it is never sold",
        ),
        Check(
            "online_day_cancellations_equal_silver",
            f"SELECT ABS((SELECT SUM(cancelled_orders) FROM {gold('fct_sales_online_day')}) "
            f"- (SELECT COUNT(*) FROM {cancels})) "
            f"+ ABS((SELECT SUM(orders) FROM {gold('fct_sales_online_day')}) "
            f"- (SELECT SUM(transactions) FROM {day} WHERE channel = 'ONLINE'))",
            expect_zero(),
            "cancelled and completed online orders = silver cancellations and the online receipts",
        ),
        Check(
            "web_completed_orders_match_online_receipts",
            f"WITH days AS (SELECT business_date, SUM(completed_orders) AS completed "
            f"FROM {gold('fct_sales_web_day')} GROUP BY business_date), "
            f"receipts AS (SELECT business_date, COUNT(DISTINCT txn_id) AS n FROM {lines} "
            "WHERE channel = 'ONLINE' AND txn_type = 'SALE' AND order_origin <> 'ENDLESS_AISLE' "
            "GROUP BY business_date) "
            "SELECT ABS(SUM(d.completed) - SUM(COALESCE(r.n, 0))) "
            "/ NULLIF(SUM(COALESCE(r.n, 0)), 0) "
            "FROM days AS d LEFT JOIN receipts AS r USING (business_date) "
            # DEV mixes a frozen receipt snapshot with a fresh funnel: compare common days.
            "WHERE d.business_date <= (SELECT MAX(business_date) FROM receipts)",
            expect_at_most(WEB_TOLERANCE),
            "web orders placed minus cancelled = web and app sale receipts of the same days "
            f"(within {WEB_TOLERANCE:.1%}: the funnel is written when the day is over)",
        ),
        Check(
            "web_cancelled_match_cancellations",
            f"SELECT ABS((SELECT SUM(cancelled_orders) FROM {gold('fct_sales_web_day')}) "
            f"- (SELECT COUNT(*) FROM {cancels} "
            f"WHERE business_date IN (SELECT business_date FROM {gold('fct_sales_web_day')}))) "
            f"/ NULLIF((SELECT COUNT(*) FROM {cancels}), 0)",
            expect_at_most(WEB_TOLERANCE),
            "cancelled orders in the web funnel = the cancelled orders listed (small tolerance)",
        ),
        Check(
            "void_day_equals_silver_voids",
            f"SELECT ABS((SELECT SUM(voids) FROM {gold('fct_sales_void_day')}) "
            f"- (SELECT COUNT(*) FROM {silver('sales_voids')})) "
            f"+ ABS((SELECT SUM(void_amount) FROM {gold('fct_sales_void_cashier_day')}) "
            f"- (SELECT SUM(amount) FROM {silver('sales_voids')})) "
            f"+ ABS((SELECT SUM(receipts) FROM {gold('fct_sales_void_day')}) "
            f"- (SELECT SUM(transactions) FROM {day} WHERE channel = 'STORE'))",
            expect_at_most(0.01),
            "voids and their value = silver; receipts = the STORE receipts of the day fact",
        ),
        Check(
            "basket_receipts_equal_transactions",
            f"SELECT ABS((SELECT SUM(receipts) FROM {gold('fct_sales_basket_month')}) "
            f"- (SELECT SUM(transactions) FROM {day}))",
            expect_zero(),
            "baskets (sale receipts) = transactions of the day fact",
        ),
        Check(
            "category_penetration_has_every_category",
            f"SELECT MAX(n) - MIN(n) FROM (SELECT category, SUM(receipts_total) AS n "
            f"FROM {gold('fct_sales_basket_category_month')} GROUP BY category)",
            expect_zero(),
            "every category has a row in every store-month: the base receipts are equal",
        ),
        Check(
            "category_pairs_have_every_pair",
            f"SELECT MAX(n) - MIN(n) FROM (SELECT category_a, category_b, SUM(receipts_total) AS n "
            f"FROM {gold('fct_sales_basket_pair_month')} GROUP BY category_a, category_b)",
            expect_zero(),
            "every pair has a row in every region-month: the base receipts are equal",
        ),
        Check(
            "calendar_day_equals_store_day",
            f"SELECT ABS((SELECT SUM(net_sales) FROM {gold('fct_sales_calendar_day')}) "
            f"- (SELECT SUM(net_sales) FROM {day} "
            "WHERE channel = 'STORE' AND NOT is_virtual))",
            expect_at_most(0.01),
            "net sales of the calendar fact = the physical stores of the day fact",
        ),
    ]
    for view, measure, fact, expression in VIEW_TOTALS:
        checks.append(
            Check(
                f"{view}_matches_gold",
                f"SELECT ABS((SELECT MEASURE({measure}) FROM {semantic(view)}) "
                f"- (SELECT {expression} FROM {gold(fact)}))",
                expect_at_most(0.01),
                f"{measure} in the metric view = {expression} of {fact}",
            )
        )
    checks.extend(ratio_check(spec, catalog, gold_schema, semantic_schema) for spec in RATIO_SPECS)
    return checks


def build_checks(
    catalog: str, silver_schema: str, gold_schema: str, semantic_schema: str = "semantic"
) -> list[Check]:
    silver = lambda t: qualified_name(catalog, silver_schema, t)  # noqa: E731
    gold = lambda t: qualified_name(catalog, gold_schema, t)  # noqa: E731
    semantic = lambda t: qualified_name(catalog, semantic_schema, t)  # noqa: E731
    # Rejected silver rows of one table: all quarantines share ops.quarantine.
    quarantine = lambda t: (  # noqa: E731
        f"(SELECT * FROM {qualified_name(catalog, 'ops', 'quarantine')} WHERE table_name = "
        f"'{catalog}.{silver_schema}.{t}')"
    )
    store_mv, category_mv = semantic("sales_store_metrics"), semantic("sales_category_metrics")
    channel_mv = semantic("sales_channel_metrics")
    kpi_select = ", ".join(f"MEASURE({k}) AS {k}" for k in KPI_COLUMNS)
    kpi_cols = ", ".join(f"mv.{k}" for k in KPI_COLUMNS)

    return [
        Check(
            "gold_store_monthly_not_empty",
            f"SELECT COUNT(*) FROM {gold('fct_sales_store_month')}",
            expect_positive(),
        ),
        Check(
            "silver_lines_unique_key",
            "SELECT COUNT(*) - COUNT(DISTINCT txn_id, line_no) "
            f"FROM {silver('sales_transaction_lines')}",
            expect_zero(),
        ),
        Check(
            "quarantine_share_below_1pct",
            f"SELECT (SELECT COUNT(*) FROM {quarantine('sales_transaction_lines')}) "
            f"/ (SELECT COUNT(*) FROM {silver('sales_transaction_lines')})",
            expect_at_most(MAX_QUARANTINE_SHARE),
        ),
        Check(
            "every_store_has_traffic_and_sales",
            f"SELECT COUNT(*) FROM {gold('fct_sales_store_month')} "
            "WHERE traffic = 0 OR transactions = 0",
            expect_zero(),
        ),
        Check(
            "member_receipts_equal_silver_member_lines",
            f"SELECT ABS((SELECT SUM(net_sales) FROM {gold('fct_sales_member_txn')}) "
            "- (SELECT SUM(CASE WHEN txn_type = 'SALE' THEN net_amount ELSE -net_amount END) "
            f"FROM {silver('sales_transaction_lines')} WHERE customer_id IS NOT NULL))",
            expect_at_most(0.01),
            "member net sales (gold, per receipt) = member lines in silver",
        ),
        Check(
            "category_totals_reconcile_with_store_totals",
            f"SELECT ABS((SELECT SUM(net_sales) FROM {gold('fct_sales_category_month')}) "
            f"- (SELECT SUM(net_sales) FROM {gold('fct_sales_store_month')}))",
            expect_at_most(0.01),
        ),
        Check(
            "metric_view_net_sales_matches_gold",
            f"SELECT ABS((SELECT MEASURE(net_sales) FROM {store_mv}) "
            f"- (SELECT SUM(net_sales) FROM {gold('fct_sales_store_month')}))",
            expect_at_most(0.01),
        ),
        Check(
            "category_metric_view_matches_gold",
            f"SELECT ABS((SELECT MEASURE(net_sales) FROM {category_mv}) "
            f"- (SELECT SUM(net_sales) FROM {gold('fct_sales_category_month')}))",
            expect_at_most(0.01),
        ),
        Check(
            "store_kpis_match_python_reference",
            f"WITH mv AS (SELECT store_id, month, {kpi_select} FROM {store_mv} GROUP BY ALL) "
            "SELECT g.store_id, g.month, g.open_date, g.is_comparable, g.gross_sales, "
            "g.discounts, g.returns, g.cogs, g.traffic, g.transactions, g.units_sold, "
            f"g.selling_area_m2, {kpi_cols} "
            f"FROM {gold('fct_sales_store_month')} AS g JOIN mv USING (store_id, month)",
            evaluate_store_kpis,
        ),
        Check(
            "sssg_matches_python_reference",
            f"WITH mv AS (SELECT month, MEASURE(same_store_sales_growth) AS sssg "
            f"FROM {store_mv} GROUP BY ALL) "
            "SELECT g.month, g.store_id, g.open_date, g.net_sales, g.net_sales_py, mv.sssg "
            f"FROM {gold('fct_sales_store_month')} AS g JOIN mv USING (month)",
            evaluate_sssg,
        ),
        Check(
            "atv_equals_upt_times_asp",
            f"SELECT region, month, MEASURE(atv), MEASURE(upt), MEASURE(asp) "
            f"FROM {store_mv} GROUP BY ALL",
            evaluate_atv_identity,
        ),
        # Phase 8: the product-day and channel-month facts add up to the day fact, online
        # stays out of the store month fact, and the online metric view matches gold.
        Check(
            "product_day_matches_store_day",
            f"SELECT ABS((SELECT SUM(net_sales) FROM {gold('fct_sales_product_day')}) "
            f"- (SELECT SUM(net_sales) FROM {gold('fct_sales_store_day')})) "
            f"+ ABS((SELECT SUM(units_sold) FROM {gold('fct_sales_product_day')}) "
            f"- (SELECT SUM(units_sold) FROM {gold('fct_sales_store_day')}))",
            expect_at_most(0.01),
            "net sales and units per product and day = per store and day (all channels)",
        ),
        Check(
            "channel_month_matches_store_day",
            f"SELECT ABS((SELECT SUM(net_sales) FROM {gold('fct_sales_channel_month')}) "
            f"- (SELECT SUM(net_sales) FROM {gold('fct_sales_store_day')})) "
            f"+ ABS((SELECT SUM(transactions) FROM {gold('fct_sales_channel_month')}) "
            f"- (SELECT SUM(transactions) FROM {gold('fct_sales_store_day')}))",
            expect_at_most(0.01),
            "net sales and receipts per store, month and channel = per store and day",
        ),
        Check(
            "store_month_excludes_online",
            f"SELECT ABS((SELECT SUM(net_sales) FROM {gold('fct_sales_store_month')}) "
            f"- (SELECT SUM(net_sales) FROM {gold('fct_sales_store_day')} "
            "WHERE channel = 'STORE' AND NOT is_virtual))",
            expect_at_most(0.01),
            "store KPIs read physical stores in the STORE channel only; online never enters them",
        ),
        Check(
            "online_metric_view_matches_gold",
            f"SELECT ABS((SELECT MEASURE(online_net_sales) FROM {channel_mv}) "
            f"- (SELECT COALESCE(SUM(net_sales), 0) FROM {gold('fct_sales_channel_month')} "
            "WHERE channel = 'ONLINE'))",
            expect_at_most(0.01),
            "online net sales in the metric view = ONLINE rows of the channel month fact",
        ),
        *phase_13_2_checks(catalog, silver_schema, gold_schema, semantic_schema),
    ]
