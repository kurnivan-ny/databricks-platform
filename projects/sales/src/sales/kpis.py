"""Reference implementation of the sales KPI definitions (see docs/kpi-definitions.md).

The production formulas live in the Unity Catalog metric views
(src/metric_views/*.yaml). This module restates them in plain Python so that:

* unit tests document and pin the business definitions, and
* the integration quality checks can recompute KPIs independently from the gold
  base measures and compare them with what the metric views return.

Keep the two in sync: a definition change must update both, plus the docs.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, fields
from datetime import date

COMPARABLE_AFTER_FULL_MONTHS = 12


@dataclass(frozen=True)
class BaseMeasures:
    """Additive measures for any slice (store-month, region-month, total, ...)."""

    gross_sales: float = 0.0
    discounts: float = 0.0
    returns: float = 0.0
    cogs: float = 0.0
    traffic: float = 0.0
    transactions: float = 0.0
    units_sold: float = 0.0
    selling_area_m2: float = 0.0  # summed per store-month row

    def __add__(self, other: BaseMeasures) -> BaseMeasures:
        return BaseMeasures(
            **{f.name: getattr(self, f.name) + getattr(other, f.name) for f in fields(self)}
        )

    @property
    def net_sales(self) -> float:
        """Net sales = gross sales - discounts - returns (excluding VAT)."""
        return self.gross_sales - self.discounts - self.returns


def safe_div(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or not denominator:
        return None
    return numerator / denominator


def compute_kpis(m: BaseMeasures) -> dict[str, float | None]:
    net = m.net_sales
    gross_margin = net - m.cogs
    return {
        "net_sales": net,
        "gross_margin": gross_margin,
        "gross_margin_pct": safe_div(gross_margin, net),
        "sales_per_m2": safe_div(net, m.selling_area_m2),
        "traffic": m.traffic,
        "transactions": m.transactions,
        "conversion_rate": safe_div(m.transactions, m.traffic),
        "atv": safe_div(net, m.transactions),
        "upt": safe_div(m.units_sold, m.transactions),
        "asp": safe_div(net, m.units_sold),
        "return_rate": safe_div(m.returns, m.gross_sales),
        "discount_rate": safe_div(m.discounts, m.gross_sales),
    }


def add_months(month_start: date, months: int) -> date:
    """Shift a first-of-month date by ``months`` (result is also a first-of-month)."""
    if month_start.day != 1:
        raise ValueError(f"{month_start} is not the first day of a month")
    index = month_start.year * 12 + (month_start.month - 1) + months
    return date(index // 12, index % 12 + 1, 1)


def first_full_month(open_date: date) -> date:
    """First calendar month the store traded for the whole month."""
    month = open_date.replace(day=1)
    return month if open_date.day == 1 else add_months(month, 1)


def is_comparable(
    open_date: date, month_start: date, full_months: int = COMPARABLE_AFTER_FULL_MONTHS
) -> bool:
    """A store is comparable in a month once it has traded ``full_months`` full months
    before that month (e.g. opened 2025-09-15 -> first full month 2025-10 -> comparable
    from 2026-10)."""
    return add_months(first_full_month(open_date), full_months) <= month_start


@dataclass(frozen=True)
class StoreMonth:
    is_comparable: bool
    net_sales: float
    net_sales_py: float | None  # same store, same month last year (like-for-like days)


def same_store_sales_growth(rows: Iterable[StoreMonth]) -> float | None:
    """SSSG = comparable stores' net sales / their net sales same period last year - 1.

    Only comparable stores with prior-year data are included, on both sides.
    """
    current = prior = 0.0
    for row in rows:
        if row.is_comparable and row.net_sales_py is not None:
            current += row.net_sales
            prior += row.net_sales_py
    ratio = safe_div(current, prior)
    return None if ratio is None else ratio - 1


# ---------------------------------------------------------------------------------------------
# Phase 13.2 KPIs: hours, baskets, payments, voids, online, O2O, gift cards, aligned last year.
# Every KPI is a ratio of two sums (or a growth against the sum of last year), so it is right at
# any level. Each function takes the base measures of the metric view by name (the measure names
# of src/metric_views/sales_*_metrics.yaml) and returns None when the denominator is 0.
# ---------------------------------------------------------------------------------------------

Measures = Mapping[str, float]


def ratio(numerator: str, denominator: str) -> Callable[[Measures], float | None]:
    return lambda m: safe_div(m[numerator], m[denominator])


def growth(current: str, last_year: str) -> Callable[[Measures], float | None]:
    """Relative change against last year (0.05 = +5 %), None without a last-year value."""

    def compute(m: Measures) -> float | None:
        ratio_ = safe_div(m[current], m[last_year])
        return None if ratio_ is None else ratio_ - 1

    return compute


def attach_lift(m: Measures) -> float | None:
    """Lift of a category pair = receipts with both x all receipts / (receipts with A x with B).
    1 = bought together as often as if independent."""
    return safe_div(
        m["pair_receipts"] * m["pair_base_receipts"], m["receipts_with_a"] * m["receipts_with_b"]
    )


def boris_share(m: Measures) -> float | None:
    """Share of customer online returns made in a store (uncollected orders are no return)."""
    return safe_div(m["boris_returns"], m["boris_returns"] + m["courier_returns"])


EXT_KPIS: dict[str, Callable[[Measures], float | None]] = {
    # hours (sales_hourly_metrics)
    "sales_per_hour": ratio("net_sales", "active_hours"),
    "transactions_per_hour": ratio("transactions", "active_hours"),
    "peak_hour_share": ratio("peak_hour_net_sales", "net_sales"),
    # baskets (sales_basket_metrics, sales_basket_category_metrics, sales_basket_pair_metrics)
    "items_per_basket": ratio("basket_units", "basket_receipts"),
    "basket_value": ratio("basket_sales", "basket_receipts"),
    "categories_per_basket": ratio("category_lines", "basket_receipts"),
    "multi_category_share": ratio("multi_category_receipts", "basket_receipts"),
    "single_item_share": ratio("single_item_receipts", "basket_receipts"),
    "category_penetration": ratio("receipts_with_category", "base_receipts"),
    "attach_rate": ratio("pair_receipts", "receipts_with_a"),
    "pair_support": ratio("pair_receipts", "pair_base_receipts"),
    "pair_lift": attach_lift,
    # payments (sales_payment_metrics): shares of the sale value by payment method
    "cash_share": ratio("cash_sales", "payment_sales"),
    "card_share": ratio("card_sales", "payment_sales"),
    "qris_share": ratio("qris_sales", "payment_sales"),
    "ewallet_share": ratio("ewallet_sales", "payment_sales"),
    "gift_card_share": ratio("gift_card_tender", "payment_sales"),
    # voids (sales_void_metrics)
    "void_rate": ratio("voids", "void_receipts"),
    "void_value_rate": ratio("void_amount", "void_gross_sales"),
    # web funnel and online orders (sales_web_metrics, sales_online_order_metrics)
    "online_conversion_rate": ratio("web_orders_completed", "web_sessions"),
    "add_to_cart_rate": ratio("web_add_to_cart", "web_sessions"),
    "cart_to_order_rate": ratio("web_orders_completed", "web_add_to_cart"),
    "online_cancel_rate": ratio("cancelled_orders", "placed_orders"),
    "out_of_stock_cancel_rate": ratio("cancelled_out_of_stock", "placed_orders"),
    # O2O (sales_o2o_metrics)
    "boris_share": boris_share,
    "uncollected_rate": ratio("uncollected_orders", "click_collect_pickups"),
    "store_fulfilled_share": ratio("store_fulfilled_orders", "o2o_online_orders"),
    # gift cards (sales_giftcard_metrics)
    "gift_card_redemption_rate": ratio("gift_card_redeemed", "gift_card_issued"),
    "gift_card_breakage_rate": ratio("gift_card_breakage", "gift_card_issued"),
    # holiday calendar (sales_calendar_metrics): growth on the aligned last year, new-store share
    "aligned_net_sales_yoy": growth("aligned_net_sales", "aligned_net_sales_py"),
    "weekday_net_sales_yoy": growth("weekday_net_sales", "weekday_net_sales_py"),
    "comp_store_net_sales_yoy": growth("comp_store_net_sales", "comp_store_net_sales_py"),
    "new_store_share": ratio("new_store_net_sales", "net_sales"),
}
