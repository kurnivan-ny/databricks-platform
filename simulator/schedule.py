"""Pure calendar, price and traffic schedules: functions of (seed, id, day) only.

Nothing here reads the database, so any day can be re-simulated and gives the same answer.
"""

from __future__ import annotations

import bisect
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import cache

from simulator import holidays, terms
from simulator import reference as ref
from simulator.config import ANNUAL_GROWTH, HORIZON_END, START_DATE, TRAFFIC_SCALE
from simulator.rng import make_rng

DOW_FACTOR = (0.85, 0.85, 0.90, 0.95, 1.10, 1.40, 1.20)  # Monday..Sunday
MONTH_FACTOR = (0.85, 0.80, 0.90, 0.95, 1.00, 1.00, 1.05, 1.00, 0.95, 1.00, 1.15, 1.45)
RAMP_UP_DAYS = 90  # a new store reaches full traffic after ~3 months
STORE_LEAD_DAYS = 14  # a new store is created in mdm this long before it opens
PRODUCT_LEAD_DAYS = 7  # a new product is created in mdm this long before its launch
MARKDOWN_PCT = 30
_WINTER = (1.6, 1.5, 1.0, 0.7, 0.5, 0.4, 0.4, 0.5, 0.7, 1.0, 1.4, 1.7)
_SUMMER = tuple(_WINTER[(m + 6) % 12] for m in range(12))

_CENT = Decimal("0.01")


def money(value: float | Decimal | str) -> Decimal:
    return Decimal(str(value)).quantize(_CENT, rounding=ROUND_HALF_UP)


# ----------------------------------------------------------------------------- calendar


def holiday(day: date) -> tuple[str, bool] | None:
    """(name, True) on a religious or national holiday of ``mdm.holidays``."""
    return holidays.calendar_holiday(day)


def is_peak(day: date) -> bool:
    return (day.month, day.day) >= (11, 15)


def retail_week(day: date) -> date:
    return day - timedelta(days=day.weekday())


def seasonality(day: date) -> float:
    """Relative demand of a day from the weekday and the month only; about 1.0 on average."""
    return DOW_FACTOR[day.weekday()] * MONTH_FACTOR[day.month - 1]


def store_seasonality(day: date) -> float:
    """Store demand: weekday x month x the holiday and payday effects of ``mdm.holidays``
    (0 on a day the stores are closed)."""
    return seasonality(day) * holidays.store_factor(day)


def online_seasonality(day: date) -> float:
    """Online demand: weekday x month x shopping events, Ramadan and payday effects."""
    return seasonality(day) * holidays.online_factor(day)


def calendar_row(day: date) -> tuple:
    h = holiday(day)
    return (day, h is not None, h[0] if h else None, retail_week(day), is_peak(day))


def month_start(day: date) -> date:
    return day.replace(day=1)


def next_month(month: date) -> date:
    return (month.replace(day=28) + timedelta(days=4)).replace(day=1)


def month_end(day: date) -> date:
    return next_month(day) - timedelta(days=1)


# ----------------------------------------------------------------------------- stores


def store_visible(store: ref.StoreRef, day: date) -> bool:
    """The store exists in master data (created shortly before it opens)."""
    return day >= store.open_date - timedelta(days=STORE_LEAD_DAYS)


def store_open(store: ref.StoreRef, day: date) -> bool:
    """The store has opened (it may still be closed for a holiday: see ``store_trading``)."""
    return day >= store.open_date and day >= START_DATE


def store_trading(store: ref.StoreRef, day: date) -> bool:
    """The store is open and not closed for a holiday (Idul Fitri days 1 and 2)."""
    return store_open(store, day) and not holidays.closed(day)


def traffic_mean(store: ref.StoreRef, day: date) -> float:
    """Expected visitors of a physical store; 0 before it opens and for the online store."""
    if store.is_online or not store_open(store, day):
        return 0.0
    years = (day - START_DATE).days / 365.25
    ramp = min(1.0, 0.6 + 0.4 * (day - store.open_date).days / RAMP_UP_DAYS)
    return (
        store.base_traffic
        * TRAFFIC_SCALE
        * store_seasonality(day)
        * (1 + ANNUAL_GROWTH) ** years
        * ramp
    )


# ----------------------------------------------------------------------------- products


def product_visible(product: ref.ProductRef, day: date) -> bool:
    """The product exists in master data (created shortly before launch)."""
    return day >= product.launch_date - timedelta(days=PRODUCT_LEAD_DAYS)


def product_deleted(product: ref.ProductRef, day: date) -> bool:
    window = ref.DISCONTINUED.get(product.product_id)
    if window is None:
        return False
    start, relaunch = window
    return day >= start and (relaunch is None or day < relaunch)


def product_sellable(product: ref.ProductRef, day: date) -> bool:
    return day >= product.launch_date and not product_deleted(product, day)


def season_factor(product: ref.ProductRef, day: date) -> float:
    if product.season == "W":
        return _WINTER[day.month - 1]
    if product.season == "S":
        return _SUMMER[day.month - 1]
    return 1.0


@cache
def _price_path(product_id: str) -> tuple[tuple[date, ...], tuple[tuple[Decimal, Decimal], ...]]:
    """List price and cost over time as (dates, [(price, cost), ...]): random changes every
    100-220 days plus a 3 % list increase every 1 January after the first."""
    product = ref.PRODUCT_BY_ID[product_id]
    rng = make_rng("price", product_id)
    events: list[tuple[date, float]] = []
    day = START_DATE + timedelta(days=rng.randrange(30, 200))
    while day <= HORIZON_END:
        step = rng.uniform(0.03, 0.08) * (1 if rng.random() < 0.7 else -1)
        events.append((day, step))
        day += timedelta(days=rng.randrange(100, 220))
    events += [(date(y, 1, 1), 0.03) for y in range(START_DATE.year + 1, HORIZON_END.year + 1)]
    events.sort()
    price, cost = money(product.unit_price), money(product.unit_cost)
    dates, values = [START_DATE], [(price, cost)]
    for when, step in events:
        if product.category == ref.GROCERY:  # cheap lines move in 5-cent steps
            new_price = max(Decimal("0.50"), money(round(float(price) * (1 + step) * 20) / 20))
        else:
            new_price = max(Decimal("0.90"), money(round(float(price) * (1 + step)) - 0.10))
        if new_price == price:
            continue
        cost = money(float(cost) * (1 + step / 2))
        price = new_price
        dates.append(when)
        values.append((price, cost))
    return tuple(dates), tuple(values)


def list_price(product: ref.ProductRef, day: date) -> tuple[Decimal, Decimal]:
    """(list price, unit cost) on ``day``."""
    dates, values = _price_path(product.product_id)
    price, cost = values[max(0, bisect.bisect_right(dates, day) - 1)]
    commission = terms.commission_pct(product.product_id, day)
    if commission:  # consignment: the retailer's "cost" is the price less its commission
        cost = money(float(price) * (100 - commission) / 100)
    return price, cost


def markdown_pct(product: ref.ProductRef, day: date) -> int:
    """Seasonal clearance: winter lines 6 Jan .. 20 Feb, summer lines 10 Aug .. 20 Sep."""
    md = (day.month, day.day)
    if product.season == "W" and (1, 6) <= md <= (2, 20):
        return MARKDOWN_PCT
    if product.season == "S" and (8, 10) <= md <= (9, 20):
        return MARKDOWN_PCT
    return 0


def shelf_price(product: ref.ProductRef, day: date) -> tuple[Decimal, str]:
    """(price on the shelf, reason): the list price, or the markdown price in a clearance."""
    price, _ = list_price(product, day)
    pct = markdown_pct(product, day)
    if not pct:
        return price, "LIST"
    return max(Decimal("0.90"), money(round(float(price) * (100 - pct) / 100) - 0.10)), "MARKDOWN"
