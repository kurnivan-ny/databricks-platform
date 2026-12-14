"""Finance sources: operating expense budget, store capex and straight-line depreciation.

* ``finance.opex_budget``: per store, month and expense category (those of
  ``finance.store_expenses``): rent and utilities from the floor area, staff from the roster,
  marketing from expected sales, each with a small planning error.
* ``finance.store_capex``: every physical store has an opening fit-out (dated a week before it
  opens; the ones before the history are published on the first day) and a few stores were
  refurbished during the history.
* ``finance.depreciation``: straight line over the useful life, one row per capex item and
  month, starting the month after the capex date.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from functools import cache, lru_cache

from simulator import people, schedule
from simulator import reference as ref
from simulator.config import START_DATE
from simulator.demand import DELIVERY_SHARE, expected_online_orders
from simulator.rng import make_rng
from simulator.schedule import money

# ----------------------------------------------------------------------------- capex

# asset type, per m2 of selling area, useful life in months
FITOUT = (
    ("LEASEHOLD_IMPROVEMENT", 280, 120),
    ("FIXTURES", 170, 84),
    ("EQUIPMENT", 85, 60),
    ("IT_POS", 35, 36),
)
REFURB = (("LEASEHOLD_IMPROVEMENT", 110, 96), ("FIXTURES", 70, 60))
REFURBISHMENTS = {  # store: date of the refurbishment
    "S001": date(2025, 9, 1),
    "S004": date(2026, 2, 16),
    "S002": date(2026, 6, 1),
    "S003": date(2026, 9, 7),
}
FITOUT_LEAD_DAYS = 7  # after the store appears in master data (14 days before opening)


@dataclass(frozen=True)
class Capex:
    capex_id: str
    store_id: str
    capex_date: date
    capex_type: str
    asset_type: str
    amount: Decimal
    useful_life_months: int

    def row(self) -> tuple:
        return (
            self.capex_id, self.store_id, self.capex_date, self.capex_type, self.asset_type,
            self.amount, self.useful_life_months,
        )  # fmt: skip


@lru_cache(maxsize=1)
def capex_plan() -> tuple[Capex, ...]:
    items = []
    for store in ref.STORES:
        area = store.selling_area_m2
        opens = store.open_date - timedelta(days=FITOUT_LEAD_DAYS)
        plans = [("OPENING_FITOUT", opens, FITOUT)]
        if store.store_id in REFURBISHMENTS:
            plans.append(("REFURBISHMENT", REFURBISHMENTS[store.store_id], REFURB))
        for kind, when, assets in plans:
            for asset, per_m2, life in assets:
                rng = make_rng("capex", store.store_id, kind, asset)
                items.append(
                    Capex(
                        f"CPX-{store.store_id}-{when:%y%m%d}-{asset[:3]}",
                        store.store_id,
                        when,
                        kind,
                        asset,
                        money(area * per_m2 * rng.uniform(0.9, 1.1)),
                        life,
                    )
                )
    return tuple(sorted(items, key=lambda c: (c.capex_date, c.capex_id)))


def capex_due(day: date) -> list[Capex]:
    """Capex booked on ``day``; older fit-outs (before the history) on the first day."""
    return [
        c
        for c in capex_plan()
        if c.capex_date == day or (day == START_DATE and c.capex_date < START_DATE)
    ]


def _add_months(month: date, n: int) -> date:
    index = month.year * 12 + month.month - 1 + n
    return date(index // 12, index % 12 + 1, 1)


def depreciation_rows(month: date) -> list[tuple]:
    """(capex_id, month, store_id, charge, net book value after the charge) for the month."""
    rows = []
    for c in capex_plan():
        first = _add_months(schedule.month_start(c.capex_date), 1)
        k = (month.year - first.year) * 12 + month.month - first.month  # 0 = first charge
        if not 0 <= k < c.useful_life_months:
            continue
        monthly = money(c.amount / c.useful_life_months)
        last = k == c.useful_life_months - 1
        charge = c.amount - monthly * k if last else monthly  # the last charge takes the rounding
        book_value = Decimal("0.00") if last else c.amount - monthly * (k + 1)
        rows.append((c.capex_id, month, c.store_id, charge, book_value))
    return rows


# ----------------------------------------------------------------------------- opex budget

AVG_BASKET = 74.0  # average net receipt (measured on the seed)
MARKETING_SHARE = 0.02
BUDGET_ERROR = (0.95, 1.06)
ONLINE_STORE_SHARE = 0.64  # of online orders booked on the virtual store (rest: a store)


@cache
def _roster(location_id: str) -> tuple[people.Employee, ...]:
    return tuple(e for e in people.employees() if e.location_id == location_id)


def expected_staff_cost(store_id: str, month: date) -> float:
    """Roster cost of a month: days worked (5 a week full time, 3 part time) x hours x rate."""
    days = (schedule.next_month(month) - month).days
    end = month + timedelta(days=days - 1)
    cost = 0.0
    for e in _roster(store_id):
        start, stop = max(e.hired_at, month), min(e.left_at or end, end)
        if stop < start:
            continue
        per_week, hours = (5, 8) if e.contract == "FULL" else (3, 5)
        cost += ((stop - start).days + 1) * per_week / 7 * hours * float(e.hourly_rate)
    return cost * 0.97  # sickness and absence


def expected_sales(store: ref.StoreRef, month: date) -> float:
    days = [month + timedelta(days=i) for i in range((schedule.next_month(month) - month).days)]
    if store.is_online:
        return sum(expected_online_orders(d) * DELIVERY_SHARE * 0.85 for d in days) * AVG_BASKET
    return sum(schedule.traffic_mean(store, d) * store.base_conversion for d in days) * AVG_BASKET


def opex_budget_rows(year: int, stores) -> list[tuple]:
    """The budget of a year for ``stores`` (months before a store opens have none)."""
    rows = []
    for store in stores:
        for m in range(1, 13):
            month = date(year, m, 1)
            if store.open_date > schedule.month_end(month):
                continue
            rng = make_rng("opex-budget", store.store_id, month)
            marketing = expected_sales(store, month) * MARKETING_SHARE * rng.uniform(*BUDGET_ERROR)
            lines = [("MARKETING", money(marketing))]
            if store.selling_area_m2:
                area = store.selling_area_m2
                utilities = area * 4 * utilities_factor(m) * rng.uniform(*BUDGET_ERROR)
                staff = expected_staff_cost(store.store_id, month) * rng.uniform(*BUDGET_ERROR)
                lines += [
                    ("RENT", money(area * 25)),
                    ("UTILITIES", money(utilities)),
                    ("STAFF", money(staff)),
                ]
            rows += [(store.store_id, month, category, amount) for category, amount in lines]
    return rows


def utilities_factor(month_number: int) -> float:
    return 1.2 if month_number in (12, 1, 2) else 1.1 if month_number in (6, 7, 8) else 1.0
