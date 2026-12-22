"""Objects shared by the steps of one simulated business day."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from typing import TYPE_CHECKING

from simulator.rng import step_rng
from simulator.tables import Out

if TYPE_CHECKING:
    from simulator.world import World


@dataclass
class Line:
    line_no: int
    product_id: str
    quantity: int
    unit_price: Decimal
    discount_amount: Decimal
    unit_cost: Decimal
    promo_id: str | None = None

    @property
    def net(self) -> Decimal:
        return self.quantity * self.unit_price - self.discount_amount


@dataclass
class Txn:
    txn_id: str
    store_id: str | None  # selling store; S900 for online orders not fulfilled by a store
    day: date
    ts: datetime
    txn_type: str  # SALE | RETURN
    channel: str  # STORE | ONLINE
    customer_id: str | None = None
    original_txn_id: str | None = None
    fulfillment_type: str | None = None  # online SALE only
    stock_location: str | None = None  # where the stock came from / went back to
    invalid: bool = False  # deliberately dirty duplicate (no store): not a real sale
    lines: list[Line] = field(default_factory=list)
    # online-to-offline (phase 12)
    order_origin: str | None = None  # online SALE: WEB | APP | ENDLESS_AISLE
    ordering_store_id: str | None = None  # ENDLESS_AISLE: the store that placed the order
    ordering_employee_id: str | None = None
    return_channel: str | None = None  # RETURN: IN_STORE | BORIS | COURIER | NOT_COLLECTED

    @property
    def net(self) -> Decimal:
        """Signed net sales: sales positive, returns negative."""
        total = sum((line.net for line in self.lines), Decimal(0))
        return total if self.txn_type == "SALE" else -total


@dataclass
class DayData:
    """What the steps of one day hand to each other."""

    traffic: dict[str, int] = field(default_factory=dict)  # store_id -> visitors (step 3)
    web: dict[str, tuple[int, int, int]] = field(default_factory=dict)  # source -> sessions...
    online_target: int = 0  # online orders expected today (step 3)
    member_visits: dict[str, list[str]] = field(default_factory=dict)  # store -> customer ids
    online_members: list[str] = field(default_factory=list)  # members ordering online
    txns: list[Txn] = field(default_factory=list)  # receipts visible at `now` (step 4)
    online_orders: list[Txn] = field(default_factory=list)  # online SALE receipts (step 4)
    # cancelled online orders of the whole day (step 4), as pos.online_order_cancellations rows
    cancelled: list[tuple] = field(default_factory=list)
    # delivery orders whose goods issue happened today (step 8), for the truck trips
    issued_orders: list = field(default_factory=list)
    lost_units: dict[tuple[str, str], int] = field(default_factory=dict)  # (store, product)
    # demand saved by endless aisle orders: lost_units + saved_units = the unmet demand
    saved_units: dict[tuple[str, str], int] = field(default_factory=dict)
    # every receipt of the day, visible at ``now`` or not (gift cards and cash counts must not
    # depend on the time of the run)
    day_txns: list[Txn] = field(default_factory=list)
    # vouchers redeemed today (step 4): (voucher, receipt, discount), written by step 5
    voucher_redemptions: list = field(default_factory=list)
    # DC work of the day for scm.manpower_shifts, filled by steps 8 and 10 and the DC shifts
    dc_units: dict[tuple[str, str, str], int] = field(default_factory=dict)  # (dc, area, brand)
    dc_hours: dict[tuple[str, str], float] = field(default_factory=dict)  # (dc, area)
    dc_cost: dict[tuple[str, str], float] = field(default_factory=dict)  # (dc, area)


@dataclass
class DayContext:
    day: date
    now: datetime
    world: World
    out: Out
    is_last: bool  # last day of this run: month-to-date figures are written
    complete: bool  # the day is over: day aggregates (stock, shifts, ...) may be written
    fraction: float = 1.0  # share of the trading hours elapsed at `now`
    data: DayData = field(default_factory=DayData)

    def rng(self, step: int, *parts: object) -> random.Random:
        return step_rng(self.day, step, *parts)

    @property
    def cutoff(self) -> datetime:
        """Events up to this time have happened: the end of a finished day, else ``now``."""
        return datetime.combine(self.day, time.max) if self.complete else self.now

    def visible(self, ts: datetime) -> bool:
        """Has this event happened yet at ``now``? (today's receipts appear gradually)"""
        return ts <= self.now
