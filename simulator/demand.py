"""Demand model: which products shoppers pick, and how many units a location should sell.

``expected_daily_units`` is a pure function of the day (no database, no randomness). Opening
stock and the stub replenishment of part A use it; part B can use the ledger's observed
``avg_daily_sales`` instead.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from functools import cache

from simulator import holidays, schedule
from simulator import reference as ref
from simulator.config import START_DATE, WEB_CONVERSION, WEB_SESSIONS_PER_DAY
from simulator.rng import make_rng

LINE_COUNT_WEIGHTS = ((1, 0.42), (2, 0.30), (3, 0.16), (4, 0.08), (5, 0.04))
AVG_LINES = sum(n * w for n, w in LINE_COUNT_WEIGHTS)
MULTI_UNIT_SHARE = 0.12
AVG_UNITS_PER_LINE = 1 + MULTI_UNIT_SHARE
ONLINE_GROWTH = 0.15  # online sessions grow faster than store traffic
DELIVERY_SHARE = 0.75  # of online orders (the rest is click and collect)


@dataclass
class Promo:
    promo_id: str
    name: str
    mechanism: str  # PCT_OFF | BUY_X_GET_Y
    discount_pct: Decimal
    start_date: date
    end_date: date
    funding_pct: Decimal
    items: set[tuple[str, str | None]] = field(default_factory=set)  # (product, store | None)

    def active(self, day: date) -> bool:
        return self.start_date <= day <= self.end_date

    def applies(self, product_id: str, store_id: str | None) -> bool:
        return (product_id, None) in self.items or (product_id, store_id) in self.items

    def applies_anywhere(self, store_id: str) -> bool:
        return any(s is None or s == store_id for _, s in self.items)

    def uplift(self) -> float:
        """Pick-weight multiplier of a promoted product (20 % off -> x1.8, buy 2 get 1 -> x2.2)."""
        return 1.0 + 4.0 * float(self.discount_pct) / 100.0 * (
            1.1 if self.mechanism == "BUY_X_GET_Y" else 1.0
        )


@cache
def taste(store_id: str, product_id: str) -> float:
    """Local taste: some products sell better in some stores (fixed per store and product)."""
    return make_rng("taste", store_id, product_id).uniform(0.6, 1.5)


def base_weight(product: ref.ProductRef, store_id: str, day: date) -> float:
    return (
        product.popularity
        * schedule.season_factor(product, day)
        * holidays.category_factor(product.category, day)
        * taste(store_id, product.product_id)
    )


def expected_daily_units(store_id: str, product_id: str, day: date) -> float:
    """Units a physical store is expected to sell of one product on an average-stock day."""
    store = ref.STORE_BY_ID[store_id]
    visitors = schedule.traffic_mean(store, day)
    if not visitors:
        return 0.0
    products = [p for p in ref.PRODUCTS if schedule.product_sellable(p, day)]
    total = sum(base_weight(p, store_id, day) for p in products)
    product = ref.PRODUCT_BY_ID[product_id]
    if not total or not schedule.product_sellable(product, day):
        return 0.0
    share = base_weight(product, store_id, day) / total
    return visitors * store.base_conversion * AVG_LINES * AVG_UNITS_PER_LINE * share


def expected_online_orders(day: date) -> float:
    years = (day - START_DATE).days / 365.25
    sessions = (
        WEB_SESSIONS_PER_DAY * (1 + ONLINE_GROWTH) ** years * schedule.online_seasonality(day)
    )
    return sessions * WEB_CONVERSION


def expected_dc_daily_units(dc_id: str, product_id: str, day: date) -> float:
    """Units a DC ships per day: its stores' replenishment plus the online deliveries."""
    stores = [s for s in ref.STORES if s.dc_id == dc_id]
    stock = sum(expected_daily_units(s.store_id, product_id, day) for s in stores)
    product = ref.PRODUCT_BY_ID[product_id]
    if not schedule.product_sellable(product, day):
        return 0.0
    products = [p for p in ref.PRODUCTS if schedule.product_sellable(p, day)]
    share = base_weight(product, "S900", day) / sum(base_weight(p, "S900", day) for p in products)
    online = (
        expected_online_orders(day)
        * DELIVERY_SHARE
        * AVG_LINES
        * AVG_UNITS_PER_LINE
        * share
        / len(ref.DCS)
    )
    return stock + online


def money(value: float | Decimal) -> Decimal:
    return schedule.money(value)
