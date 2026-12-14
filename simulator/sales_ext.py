"""Phase 12 sales sources: payment method, till voids, cancelled online orders, web funnel, NPS.

Everything here is a pure function of ids and days (or draws from a stream named by day and
step), so a re-run writes the same rows. Streams are separate from the ones of ``s04_sales`` so
the receipts of the earlier phases do not change.
"""

from __future__ import annotations

import math
import random
import zlib
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import cache

from simulator import people
from simulator.config import CLOSE_HOUR, OPEN_HOUR, SEED, START_DATE
from simulator.rng import make_rng

# ----------------------------------------------------------------------------- payment method

METHODS = ("CASH", "DEBIT", "CREDIT", "QRIS", "EWALLET")
# share of receipts on 2025-01-01 and from 2026-12-31 (linear in between); QRIS grows
STORE_MIX = ((38, 26, 14, 14, 8), (22, 22, 14, 32, 10))
ONLINE_MIX = ((0, 12, 28, 22, 38), (0, 10, 22, 38, 30))  # no cash online
MIX_DAYS = 730


def unit_hash(*parts: object) -> float:
    """A stable number in [0, 1) from ids (cheap: used for every receipt)."""
    return zlib.crc32("|".join(str(p) for p in (SEED, *parts)).encode()) / 2**32


def mix(day: date, online: bool) -> tuple[float, ...]:
    start, end = ONLINE_MIX if online else STORE_MIX
    t = min(1.0, max(0.0, (day - START_DATE).days / MIX_DAYS))
    return tuple(a + (b - a) * t for a, b in zip(start, end, strict=True))


def payment_method(txn_id: str, day: date, online: bool) -> str:
    weights = mix(day, online)
    point = unit_hash("pay", txn_id) * sum(weights)
    total = 0.0
    for method, weight in zip(METHODS, weights, strict=True):
        total += weight
        if point < total:
            return method
    return METHODS[-1]


# ----------------------------------------------------------------------------- voids

VOID_RATES = (  # per receipt of the store and day
    ("LINE_VOID", 0.012),
    ("RECEIPT_CANCEL", 0.005),
    ("NO_SALE", 0.008),
    ("REFUND_NO_RECEIPT", 0.0006),
)
OUTLIER_SHARE = 0.07  # of the till staff void far more than the rest
ROLE_WEIGHT = {"Cashier": 1.0, "Supervisor": 0.4, "Sales Associate": 0.2, "Store Manager": 0.1}


def poisson(rng: random.Random, lam: float) -> int:
    if lam <= 0:
        return 0
    if lam > 30:
        return max(0, round(rng.gauss(lam, math.sqrt(lam))))
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


@cache
def outlier_factor(employee_id: str) -> float:
    """How much more (or less) than average an employee voids: a few are far above."""
    rng = make_rng("void-outlier", employee_id)
    if rng.random() < OUTLIER_SHARE:
        return rng.uniform(6.0, 10.0)
    return rng.uniform(0.4, 1.6)


@cache
def _store_staff(store_id: str) -> tuple[people.Employee, ...]:
    return tuple(e for e in people.employees() if e.location_id == store_id)


def till_staff(store_id: str, day: date) -> list[people.Employee]:
    return [
        e
        for e in _store_staff(store_id)
        if e.employed(day) and day.weekday() not in e.days_off and e.role in ROLE_WEIGHT
    ]


def void_rows(
    rng: random.Random,
    store_id: str,
    day: date,
    receipts: int,
    pick_product,
    price_of,
) -> list[tuple]:
    """Voids of one store and day: (void_id, store, day, ts, type, employee, product, amount).

    ``pick_product(rng)`` returns a product id, ``price_of(product_id)`` its shelf price."""
    staff = till_staff(store_id, day)
    if not staff:
        return []
    weights = [outlier_factor(e.employee_id) * ROLE_WEIGHT[e.role] for e in staff]
    opened = datetime.combine(day, time(OPEN_HOUR))
    span = (CLOSE_HOUR - OPEN_HOUR) * 3600
    rows = []
    for void_type, rate in VOID_RATES:
        for _ in range(poisson(rng, receipts * rate)):
            ts = opened + timedelta(seconds=rng.randrange(span))
            employee = rng.choices(staff, weights=weights)[0].employee_id
            product, amount = None, Decimal("0.00")
            if void_type in ("LINE_VOID", "REFUND_NO_RECEIPT"):
                product = pick_product(rng)
                quantity = 2 if void_type == "LINE_VOID" and rng.random() < 0.15 else 1
                amount = price_of(product) * quantity
            elif void_type == "RECEIPT_CANCEL":
                amount = sum(
                    (price_of(pick_product(rng)) for _ in range(rng.randint(1, 4))), Decimal(0)
                )
            rows.append((ts, void_type, employee, product, amount))
    rows.sort(key=lambda r: (r[0], r[1], r[2]))
    return [
        (f"VD-{store_id}-{day:%Y%m%d}-{n:03d}", store_id, day, ts, kind, employee, product, amount)
        for n, (ts, kind, employee, product, amount) in enumerate(rows, start=1)
    ]


# ----------------------------------------------------------------------------- cancellations

CANCEL_RATE = 0.025  # of online orders placed (stock-outs add a little)
CANCEL_REASONS = (("CUSTOMER", 0.45), ("PAYMENT_FAILED", 0.30), ("OUT_OF_STOCK", 0.25))
CANCEL_MINUTES = {"CUSTOMER": (5, 180), "PAYMENT_FAILED": (1, 10), "OUT_OF_STOCK": (60, 600)}


def cancel_reason(rng: random.Random) -> str | None:
    """None, or why this online order is cancelled before it is picked."""
    if rng.random() >= CANCEL_RATE:
        return None
    return rng.choices([r for r, _ in CANCEL_REASONS], weights=[w for _, w in CANCEL_REASONS])[0]


def cancelled_at(rng: random.Random, ordered_at: datetime, reason: str) -> datetime:
    when = ordered_at + timedelta(minutes=rng.randint(*CANCEL_MINUTES[reason]))
    return min(when, datetime.combine(ordered_at.date(), time(23, 59, 59)))


# ----------------------------------------------------------------------------- web funnel

DEVICES = ("MOBILE", "DESKTOP", "TABLET")
DEVICE_SHARE_START, DEVICE_SHARE_END = (0.60, 0.32, 0.08), (0.68, 0.24, 0.08)
# relative views, add-to-cart and orders per session by device
VIEW_FACTOR, CART_FACTOR, ORDER_FACTOR = (0.9, 1.2, 1.0), (0.85, 1.3, 1.0), (0.8, 1.35, 1.0)


def device_shares(day: date) -> tuple[float, ...]:
    t = min(1.0, max(0.0, (day - START_DATE).days / MIX_DAYS))
    return tuple(a + (b - a) * t for a, b in zip(DEVICE_SHARE_START, DEVICE_SHARE_END, strict=True))


def apportion(total: int, weights: list[float]) -> list[int]:
    """Split ``total`` into whole parts in proportion to ``weights`` (largest remainder)."""
    scale = sum(weights)
    if total <= 0 or scale <= 0:
        return [0] * len(weights)
    exact = [total * w / scale for w in weights]
    parts = [math.floor(x) for x in exact]
    order = sorted(range(len(weights)), key=lambda i: (parts[i] - exact[i], i))
    for i in order[: total - sum(parts)]:
        parts[i] += 1
    return parts


def funnel_rows(
    rng: random.Random,
    day: date,
    web: dict[str, tuple[int, int, int]],
    conversion: dict[str, float],
    placed: int,
    cancelled: int,
) -> list[tuple]:
    """``pos.web_sessions_day``: the day's sessions, views and carts per source (as in
    ``pos.web_traffic``) split by device, and the orders placed spread over the same cells.
    Orders add up to ``placed``, cancelled ones to ``cancelled``."""
    sources = sorted(web)
    shares = device_shares(day)
    by_source = apportion(placed, [web[s][0] * conversion[s] for s in sources])
    cells = []
    for source, orders_source in zip(sources, by_source, strict=True):
        sessions, views, carts = web[source]
        cells.append(
            (
                source,
                apportion(sessions, list(shares)),
                apportion(views, [s * f for s, f in zip(shares, VIEW_FACTOR, strict=True)]),
                apportion(carts, [s * f for s, f in zip(shares, CART_FACTOR, strict=True)]),
                apportion(
                    orders_source, [s * f for s, f in zip(shares, ORDER_FACTOR, strict=True)]
                ),
            )
        )
    orders_flat = [o for _, _, _, _, orders in cells for o in orders]
    cancelled_flat = apportion(cancelled, [float(o) for o in orders_flat])
    rows, n = [], 0
    for source, sessions, views, carts, orders in cells:
        for d, device in enumerate(DEVICES):
            cart = max(carts[d], orders[d])
            checkouts = min(cart, orders[d] + round(orders[d] * rng.uniform(0.4, 1.2)))
            rows.append(
                (day, device, source, sessions[d], views[d], cart, checkouts, orders[d],
                 cancelled_flat[n])
            )  # fmt: skip
            n += 1
    return rows


# ----------------------------------------------------------------------------- NPS

NPS_RATE = 0.015  # of sales receipts answer the survey
NPS_BASE = 8.0
NPS_SD = 1.9


@cache
def store_nps_effect(store_id: str) -> float:
    """Some stores please customers more than others (fixed per store)."""
    return make_rng("nps-store", store_id).uniform(-0.6, 0.6)


def nps_score(txn_id: str, store_id: str, online: bool, member: bool) -> int:
    rng = make_rng("nps", txn_id)
    mean = NPS_BASE + store_nps_effect(store_id) - (0.4 if online else 0.0) + (0.3 if member else 0)
    return max(0, min(10, round(rng.gauss(mean, NPS_SD))))


def responds(txn_id: str) -> bool:
    return unit_hash("nps-reply", txn_id) < NPS_RATE
