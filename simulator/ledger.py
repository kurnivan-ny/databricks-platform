"""In-memory stock ledger per (location, product): the interface between the sales step and
the stock steps.

A location is a store id (``S001``) or a DC id (``DC01``). Quantities are signed like the
movements they become: **+ into stock, - out of stock**

    OPENING +, RECEIPT +, DC_RECEIPT +, RETURN +  |  SALE -, DC_ISSUE -, SHRINK -, DAMAGE -, SCRAP -
    COUNT_ADJ +/-

Step 4 (sales) reads and decrements it: ``sell`` is capped by stock on hand and returns the
units actually granted; the rest is lost sales. Steps 6-10 add and remove stock with
``receive`` / ``remove`` (any movement type). ``drain`` turns what happened since the last
call into movement rows (SALE and RETURN aggregated to one row per location, product and
day) and the touched stock-on-hand keys; it can be called several times a day.

The ledger is rebuilt for each run from ``inventory.stock_movements`` before the first day
(``World.load``), so re-running a day starts from the same stock.
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date

WINDOW_DAYS = 28
Key = tuple[str, str]  # (location_id, product_id)

POSITIVE_TYPES = {"OPENING", "RECEIPT", "DC_RECEIPT", "RETURN"}
NEGATIVE_TYPES = {"SALE", "DC_ISSUE", "SHRINK", "DAMAGE", "SCRAP"}


@dataclass(frozen=True)
class Movement:
    """One ``inventory.stock_movements`` row."""

    location_id: str
    product_id: str
    movement_type: str
    quantity: int  # signed
    business_date: date
    source_ref: str

    def as_row(self) -> tuple:
        return (
            self.location_id,
            self.product_id,
            self.movement_type,
            self.quantity,
            self.business_date,
            self.source_ref,
        )


class StockLedger:
    def __init__(self) -> None:
        self.qty: dict[Key, int] = {}
        self.on_order: dict[Key, int] = {}  # PART B maintains it; persisted to stock_on_hand
        self._recent: dict[Key, deque[int]] = {}  # units sold per day, last WINDOW_DAYS days
        self._sold: dict[Key, int] = defaultdict(int)  # today
        self._returned: dict[Key, int] = defaultdict(int)  # today
        self._issued: dict[Key, int] = defaultdict(int)  # DC_ISSUE units today (DC "sales")
        self._pending: list[tuple[Key, str, int, str]] = []  # other movements, not yet drained
        self._touched: set[Key] = set()

    # ------------------------------------------------------------------ reading

    def has(self, location: str, product: str) -> bool:
        return (location, product) in self.qty

    def on_hand(self, location: str, product: str) -> int:
        return self.qty.get((location, product), 0)

    def avg_daily_sales(self, location: str, product: str) -> float:
        """Mean units sold per day over the last 28 days (0 for an unknown pair)."""
        window = self._recent.get((location, product))
        return sum(window) / WINDOW_DAYS if window else 0.0

    def sold_today(self) -> dict[Key, int]:
        """Units sold today per (location, product) (before ``drain``)."""
        return dict(self._sold)

    # ------------------------------------------------------------------ step 4

    def sell(self, location: str, product: str, quantity: int) -> int:
        """Take up to ``quantity`` units out of stock; returns the units granted."""
        key = (location, product)
        granted = min(quantity, max(0, self.qty.get(key, 0)))
        if granted:
            self.qty[key] -= granted
            self._sold[key] += granted
            self._touched.add(key)
        return granted

    def restock_return(self, location: str, product: str, quantity: int) -> None:
        """A customer return puts units back on the shelf (movement type RETURN)."""
        key = (location, product)
        self.qty[key] = self.qty.get(key, 0) + quantity
        self._returned[key] += quantity
        self._touched.add(key)

    # ------------------------------------------------------------------ steps 6-10

    def receive(
        self, location: str, product: str, quantity: int, movement_type: str, source_ref: str
    ) -> None:
        """Add ``quantity`` (> 0) units: OPENING, RECEIPT, DC_RECEIPT, ..."""
        if quantity <= 0 or movement_type not in POSITIVE_TYPES | {"COUNT_ADJ"}:
            raise ValueError(f"receive({movement_type!r}, {quantity}): needs a +quantity type")
        self._apply((location, product), quantity, movement_type, source_ref)

    def remove(
        self, location: str, product: str, quantity: int, movement_type: str, source_ref: str
    ) -> int:
        """Take ``quantity`` (> 0) units out (DC_ISSUE, SHRINK, DAMAGE, COUNT_ADJ), never below
        zero; returns the units actually removed."""
        if quantity <= 0 or movement_type not in NEGATIVE_TYPES - {"SALE"} | {"COUNT_ADJ"}:
            raise ValueError(f"remove({movement_type!r}, {quantity}): needs a -quantity type")
        key = (location, product)
        taken = min(quantity, max(0, self.qty.get(key, 0)))
        if taken:
            self._apply(key, -taken, movement_type, source_ref)
            if movement_type == "DC_ISSUE":
                self._issued[key] += taken
        return taken

    def add_on_order(self, location: str, product: str, delta: int) -> None:
        """Quantity ordered and not yet received (never below 0); marks the pair touched so its
        ``stock_on_hand`` row is rewritten."""
        key = (location, product)
        self.on_order[key] = max(0, self.on_order.get(key, 0) + delta)
        self._touched.add(key)

    def _apply(self, key: Key, signed: int, movement_type: str, source_ref: str) -> None:
        self.qty[key] = self.qty.get(key, 0) + signed
        self._pending.append((key, movement_type, signed, source_ref))
        self._touched.add(key)

    # ------------------------------------------------------------------ persistence

    def drain(self, day: date) -> tuple[list[Movement], list[Key]]:
        """Movement rows of everything since the last drain, and the touched keys (their
        stock on hand is to be upserted). Clears both."""
        moves = [
            Movement(k[0], k[1], "SALE", -units, day, f"{day:%Y%m%d}")
            for k, units in sorted(self._sold.items())
        ]
        moves += [
            Movement(k[0], k[1], "RETURN", units, day, f"{day:%Y%m%d}")
            for k, units in sorted(self._returned.items())
        ]
        moves += [Movement(k[0], k[1], t, q, day, ref) for k, t, q, ref in self._pending]
        touched = sorted(self._touched)
        self._record_sales()
        self._returned.clear()
        self._pending.clear()
        self._touched.clear()
        return moves, touched

    def _record_sales(self) -> None:
        """Keep today's units sold (stores) and issued (DCs) for the rolling average."""
        for counter in (self._sold, self._issued):
            for key, units in counter.items():
                self._window(key)[-1] += units
            counter.clear()

    def _window(self, key: Key) -> deque[int]:
        if key not in self._recent:
            self._recent[key] = deque([0] * WINDOW_DAYS, maxlen=WINDOW_DAYS)
        return self._recent[key]

    def close_day(self) -> None:
        """Start the next day's sales slot in every rolling window."""
        for key in self.qty:
            self._window(key).append(0)

    def set_history(self, key: Key, daily_units: list[int]) -> None:
        """Seed the rolling window with the WINDOW_DAYS - 1 days before today (oldest first,
        last = yesterday); today's slot is added empty."""
        window = self._window(key)
        window.clear()
        window.extend(daily_units[-(WINDOW_DAYS - 1) :])
        window.append(0)


def cover_units(daily_units: float, days: float, minimum: int = 0) -> int:
    return max(minimum, math.ceil(daily_units * days))
