"""Gift cards and store credit (``pos.gift_cards``, ``pos.gift_card_ledger``).

* A gift card sale is not a merchandise sale: it never appears in ``pos.transactions`` (so it is
  out of net sales); it is an ISSUE in the ledger, a liability until redeemed.
* Issuance peaks before Lebaran and in December. Cards are GIFT_CARD (12 months) or STORE_CREDIT
  (a store refund issued as credit, 6 months).
* A redemption pays a whole store receipt (payment method GIFT_CARD) and needs balance >= the
  receipt total (and a basket of at least ``MIN_RECEIPT``) on a day up to the expiry date. About
  4 % of the gift cards are never used.
* The day after the expiry date the remaining balance is written off (EXPIRE: breakage).
* balance = ISSUE - REDEEM - EXPIRE (+ ADJUST) is never negative.

The state (cards with a balance) is in the World, loaded from the database. Every decision is a
pure function of ids and days.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from simulator import holidays
from simulator.config import CLOSE_HOUR, ONLINE_STORE_ID, OPEN_HOUR
from simulator.model import Txn
from simulator.sales_ext import poisson, unit_hash

CARDS_PER_DAY = 2.0  # on an ordinary day, all channels
ONLINE_SHARE = 0.20
VALUES = (25, 50, 100, 200)
VALUE_WEIGHTS = (35, 35, 20, 10)
GIFT_MONTHS_DAYS, CREDIT_MONTHS_DAYS = 365, 183
USE_RATE = 0.03  # chance per day that a card holder redeems
UNUSED_SHARE = 0.04  # of the cards are never redeemed
MIN_RECEIPT = Decimal(8)  # a card is not used for a tiny basket
CREDIT_SHARE = 0.10  # of the store refunds are issued as store credit


def season_factor(day: date) -> float:
    if holidays.days_to_idul_fitri(day) in range(15):  # Idul Fitri date from mdm.holidays
        return 2.5
    if day.month == 12:
        return 2.2 if day.day <= 24 else 1.2
    return 1.0


@dataclass
class Card:
    card_id: str
    issued_at: datetime
    store_id: str
    channel: str  # STORE | ONLINE
    card_type: str  # GIFT_CARD | STORE_CREDIT
    initial_value: Decimal
    expiry_date: date
    balance: Decimal
    status: str = "ACTIVE"

    @property
    def unused(self) -> bool:
        return unit_hash("gc-unused", self.card_id) < UNUSED_SHARE

    def row(self) -> tuple:
        return (
            self.card_id, self.issued_at.replace(microsecond=0), self.store_id, self.channel,
            self.card_type, self.initial_value, self.expiry_date, self.status,
        )  # fmt: skip


def _entry(card: Card, kind: str, day: date, amount: Decimal, txn_id: str | None, tag: str = ""):
    return (f"{card.card_id}-{kind}{tag}", card.card_id, day, kind, amount, txn_id)


@dataclass
class DayResult:
    pay_override: dict[str, str]  # txn_id -> 'GIFT_CARD'
    cards: list[Card]  # cards whose row changed today (new, redeemed, expired)
    entries: list[tuple]  # (entry_id, card_id, date, type, amount, txn_id), with visibility ts
    entry_ts: dict[str, datetime]


def run_day(world, day: date, rng: random.Random, txns: list[Txn], open_stores) -> DayResult:
    """Issue, redeem and expire for one day. ``txns`` are all receipts of the day (visible or
    not): the outcome must not depend on the time the run happens."""
    cards: dict[str, Card] = {}
    entries: list[tuple] = []
    stamps: dict[str, datetime] = {}
    midnight = datetime.combine(day, time())
    override: dict[str, str] = {}

    # 1. expiry: the day after the expiry date the balance is written off
    for card in sorted(world.cards.values(), key=lambda c: c.card_id):
        if day > card.expiry_date:
            entry = _entry(card, "EXPIRE", day, -card.balance, None)
            entries.append(entry)
            stamps[entry[0]] = midnight
            card.balance, card.status = Decimal("0.00"), "EXPIRED"
            cards[card.card_id] = card
    for card in cards.values():
        world.cards.pop(card.card_id, None)

    # 2. redemptions: a whole store receipt paid with the card
    eligible = sorted(
        (
            (t, t.net)
            for t in txns
            if t.txn_type == "SALE" and t.channel == "STORE" and t.store_id and not t.invalid
            and t.lines
        ),
        key=lambda pair: pair[0].txn_id,
    )  # fmt: skip
    used: set[str] = set()
    for card in sorted(world.cards.values(), key=lambda c: c.card_id):
        if card.unused or card.issued_at.date() >= day:
            continue
        if unit_hash("gc-use", card.card_id, day) >= USE_RATE:
            continue
        options = [
            (t, v) for t, v in eligible if MIN_RECEIPT <= v <= card.balance and t.txn_id not in used
        ]
        if not options:
            continue
        txn, value = options[int(unit_hash("gc-pick", card.card_id, day) * len(options))]
        used.add(txn.txn_id)
        override[txn.txn_id] = "GIFT_CARD"
        card.balance -= value
        entry = _entry(card, "REDEEM", day, -value, txn.txn_id, f"-{txn.txn_id}")
        entries.append(entry)
        stamps[entry[0]] = txn.ts
        if card.balance == 0:
            card.status = "REDEEMED"
        cards[card.card_id] = card
    for card in [c for c in cards.values() if c.status == "REDEEMED"]:
        world.cards.pop(card.card_id, None)

    # 3. refunds issued as store credit (and every refund of a receipt paid with a card)
    for txn in sorted((t for t in txns if t.txn_type == "RETURN"), key=lambda t: t.txn_id):
        if txn.channel != "STORE" or not txn.store_id or txn.invalid or not txn.lines:
            continue
        paid_by_card = override.get(txn.original_txn_id or "") == "GIFT_CARD"
        if not paid_by_card and unit_hash("gc-credit", txn.txn_id) >= CREDIT_SHARE:
            continue
        amount = -txn.net
        if amount <= 0:
            continue
        override[txn.txn_id] = "GIFT_CARD"
        card = Card(
            f"SC-{txn.txn_id}", txn.ts, txn.store_id, "STORE", "STORE_CREDIT", amount,
            day + timedelta(days=CREDIT_MONTHS_DAYS), amount,
        )  # fmt: skip
        entry = _entry(card, "ISSUE", day, amount, txn.txn_id)
        entries.append(entry)
        stamps[entry[0]] = txn.ts
        cards[card.card_id] = card
        world.cards[card.card_id] = card

    # 4. gift cards sold today
    n = poisson(rng, CARDS_PER_DAY * season_factor(day))
    stores = [s for s in open_stores if s.store_id != ONLINE_STORE_ID]
    for seq in range(1, n + 1):
        online = rng.random() < ONLINE_SHARE or not stores
        store = (
            ONLINE_STORE_ID
            if online
            else rng.choices(stores, weights=[s.base_traffic for s in stores])[0].store_id
        )
        value = Decimal(rng.choices(VALUES, weights=VALUE_WEIGHTS)[0])
        ts = datetime.combine(day, time(OPEN_HOUR)) + timedelta(
            seconds=rng.randrange((CLOSE_HOUR - OPEN_HOUR) * 3600)
        )
        card = Card(
            f"GC-{day:%Y%m%d}-{seq:03d}", ts, store, "ONLINE" if online else "STORE",
            "GIFT_CARD", value, day + timedelta(days=GIFT_MONTHS_DAYS), value,
        )  # fmt: skip
        entry = _entry(card, "ISSUE", day, value, None)
        entries.append(entry)
        stamps[entry[0]] = ts
        cards[card.card_id] = card
        world.cards[card.card_id] = card
    return DayResult(override, sorted(cards.values(), key=lambda c: c.card_id), entries, stamps)
