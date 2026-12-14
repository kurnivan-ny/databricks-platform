"""Scrap (expired goods thrown away) and the weekly near-expiry check.

The ledger knows quantities, not batches, so expiry is modelled from *days of cover*:

    cover = units on hand / average daily sales (28 days)

Goods are sold first in, first out, so the oldest units on the shelf are about ``cover`` days
old. A unit expires when it is older than the product's shelf life. Two things follow, and both
are what the scrap probability is built on:

* the longer the cover compared with the shelf life, the more stock is at risk;
* slow sellers have a long cover (an order is at least one case), short shelf life makes it
  worse.

``scrap_expected`` is the expected number of units thrown away today; the step draws the
integer with a seeded stream. ``near_expiry`` gives the units of a location that expire within
7 and 30 days at the weekly check.
"""

from __future__ import annotations

import math
import random
from datetime import date, timedelta

from simulator import reference as ref

COVER_CAP_DAYS = 90.0
MIN_DAILY = 0.05  # a pair that hardly sells is treated as selling this much per day
SCRAP_K = 0.00028  # calibrated: about 0.5 % of the units sold of the perishable range
SCRAP_POWER = 1.2
RATIO_CAP = 3.0  # beyond this much cover per shelf life the stock is gone anyway
DC_FACTOR = 0.2  # a DC rotates stock in bigger lots and ships to stores first in, first out


def cover_days(on_hand: int, avg_daily: float) -> float:
    return min(COVER_CAP_DAYS, on_hand / max(avg_daily, MIN_DAILY))


def scrap_expected(
    on_hand: int, avg_daily: float, shelf_life_days: int, is_dc: bool = False
) -> float:
    """Expected units of one (location, product) that expire today."""
    if on_hand <= 0:
        return 0.0
    ratio = min(RATIO_CAP, cover_days(on_hand, avg_daily) / shelf_life_days)
    expected = on_hand * SCRAP_K * ratio**SCRAP_POWER * (30.0 / shelf_life_days) ** 0.5
    return min(float(on_hand), expected * (DC_FACTOR if is_dc else 1.0))


def scrap_units(rng: random.Random, expected: float) -> int:
    """The whole units of an expected amount: the integer part plus one more by chance."""
    whole = math.floor(expected)
    return whole + (1 if rng.random() < expected - whole else 0)


def near_expiry(on_hand: int, avg_daily: float, shelf_life_days: int, check: date):
    """(units expiring within 7 days, within 30 days, earliest expiry date) for stock on hand.

    FIFO stock of ``cover`` days holds units aged 0..cover days, evenly spread: the units older
    than ``shelf_life - horizon`` days expire within ``horizon`` days. Units are never more than
    the stock itself, and the earliest expiry date is the oldest unit's (``shelf_life - cover``
    days away, today at the earliest)."""
    daily = max(avg_daily, on_hand / COVER_CAP_DAYS, MIN_DAILY)
    cover = min(COVER_CAP_DAYS, on_hand / daily)

    def expiring(horizon: int) -> int:
        age_limit = max(0.0, shelf_life_days - horizon)
        return min(on_hand, math.ceil(daily * max(0.0, cover - age_limit)))

    days_left = max(0, math.floor(shelf_life_days - cover))
    return expiring(7), expiring(30), check + timedelta(days=days_left)


def is_perishable(product_id: str) -> bool:
    return product_id in ref.PERISHABLE_IDS
