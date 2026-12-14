"""Merchandising plans and market data: competitor price checks and the open-to-buy budget.

* ``competitor_price``: each Monday three fictional competitors are priced for every product,
  around our list price. A competitor has a stable gap per product (A is cheaper, C dearer on
  average), week-to-week noise, and now and then a promotion week.
* ``otb_budget``: the month's open-to-buy per category at cost, from the demand the DCs are
  expected to serve (list cost), with a planning error. What was really bought is in
  ``scm.po_lines`` (po_qty x cost).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from simulator import reference as ref
from simulator import schedule
from simulator.demand import expected_dc_daily_units
from simulator.rng import make_rng
from simulator.schedule import money

# competitor, average gap to our list price, its spread, weekly noise
COMPETITORS = (
    ("Competitor A", -0.04, 0.03, 0.025),
    ("Competitor B", 0.01, 0.03, 0.02),
    ("Competitor C", 0.06, 0.04, 0.03),
)
PROMO_WEEK_CHANCE = 0.08
PROMO_DISCOUNT = (0.08, 0.20)
OTB_ERROR = (0.92, 1.12)
CATEGORIES = tuple(sorted({p.category for p in ref.PRODUCTS}))


def competitor_prices(product: ref.ProductRef, week: date) -> list[tuple[str, Decimal]]:
    """(competitor, price) for one product and Monday."""
    list_price = float(schedule.list_price(product, week)[0])
    prices = []
    for name, mean_gap, spread, noise in COMPETITORS:
        gap = make_rng("competitor-gap", name, product.product_id).gauss(mean_gap, spread)
        rng = make_rng("competitor-week", name, product.product_id, week)
        factor = 1 + gap + rng.gauss(0, noise)
        if rng.random() < PROMO_WEEK_CHANCE:
            factor *= 1 - rng.uniform(*PROMO_DISCOUNT)
        prices.append((name, max(Decimal("0.90"), money(round(list_price * factor) - 0.10))))
    return prices


def otb_budget(category: str, month: date) -> Decimal:
    """Open-to-buy at cost for a category and month."""
    sample = month.replace(day=15)
    days = (schedule.next_month(month) - month).days
    cost = 0.0
    for p in ref.PRODUCTS:
        if p.category != category:
            continue
        units = sum(
            expected_dc_daily_units(dc.dc_id, p.product_id, max(sample, p.launch_date))
            for dc in ref.DCS
        )
        cost += units * days * float(schedule.list_price(p, sample)[1])
    error = make_rng("otb", category, month).uniform(*OTB_ERROR)
    return money(cost * error)
