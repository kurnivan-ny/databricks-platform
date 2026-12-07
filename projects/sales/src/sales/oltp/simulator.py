"""Point-of-sale simulator: turns the deterministic sales generator into OLTP writes.

Commands (see ``__main__``):

* ``migrate``  apply pending schema migrations.
* ``seed``     migrate, insert store / product master data if missing, then write every
               business day from ``start`` up to now (backfill).
* ``tick``     migrate, apply a few random master-data changes (price change, product
               discontinued or relaunched), then write the days since the last receipt up to
               now. Scheduled every two hours during trading hours.

Everything is idempotent. Receipts and traffic are a pure function of (seed, store, day), so a
re-run inserts nothing new; today's receipts appear gradually (only those with a timestamp
up to *now*), and today's door-counter row grows with the share of opening hours elapsed.
Times are naive UTC, matching the generator.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from typing import Protocol

from sales.generator import (
    CLOSE_HOUR,
    OPEN_HOUR,
    GeneratorConfig,
    date_range,
    generate_traffic,
    generate_transactions,
)
from sales.oltp.migrations import Migration, discover, pending
from sales.reference_data import PRODUCTS, STORES, Product, Store

PRICE_CHANGE_CHANCE = 0.15  # per tick; ticks run every 2 h -> about one change a day
DISCONTINUE_CHANCE = 0.03
RELAUNCH_CHANCE = 0.03
MIN_ACTIVE_PRODUCTS = 15  # never discontinue below this
PRICE_STEP = (0.03, 0.08)  # relative size of a price change
BATCH_DAYS = 31  # days written per database transaction


@dataclass
class DayRows:
    traffic: list[tuple] = field(default_factory=list)  # store_id, business_date, visitors
    transactions: list[tuple] = field(default_factory=list)
    # txn_id, store_id, business_date, txn_ts, txn_type, original_txn_id
    lines: list[tuple] = field(default_factory=list)
    # txn_id, line_no, product_id, quantity, unit_price, discount_amount, unit_cost


@dataclass(frozen=True)
class Mutation:
    kind: str  # "price" | "discontinue" | "relaunch"
    product_id: str
    unit_price: Decimal | None = None


@dataclass
class Summary:
    days: int = 0
    traffic_rows: int = 0
    transactions: int = 0
    lines: int = 0
    migrations: list[str] = field(default_factory=list)
    mutations: list[Mutation] = field(default_factory=list)
    back_office: dict[str, int] = field(default_factory=dict)  # rows changed per step


class PosDatabase(Protocol):
    """What the simulator needs from the database (``postgres.PostgresPos`` in production)."""

    def applied_migrations(self) -> dict[str, str]: ...

    def apply_migration(self, migration: Migration) -> None: ...

    def insert_reference(self, stores: list[dict], products: list[dict]) -> None: ...

    def products(self) -> list[dict]: ...

    def last_business_date(self) -> date | None: ...

    def write_day(self, rows: DayRows) -> tuple[int, int, int]: ...

    def apply_mutation(self, mutation: Mutation) -> None: ...

    def sync_back_office(self, today: date) -> dict[str, int]: ...


# ------------------------------------------------------------------ pure planning


def money(value: float | Decimal) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


def catalogue(rows: Sequence[dict]) -> list[Product]:
    """Active products as the generator needs them: live price and cost, reference popularity."""
    popularity = {p.product_id: p.popularity for p in PRODUCTS}
    return [
        Product(
            r["product_id"],
            r["product_name"],
            r["category"],
            float(r["unit_price"]),
            float(r["unit_cost"]),
            popularity.get(r["product_id"], 1.0),
        )
        for r in rows
        if not r["is_deleted"]
    ]


def trading_fraction(day: date, now: datetime) -> float:
    """Share of the day's opening hours that has elapsed at ``now``."""
    if day < now.date():
        return 1.0
    if day > now.date():
        return 0.0
    opened, closed = datetime.combine(day, time(OPEN_HOUR)), datetime.combine(day, time(CLOSE_HOUR))
    elapsed = (now - opened).total_seconds() / (closed - opened).total_seconds()
    return min(1.0, max(0.0, elapsed))


def plan_day(
    day: date,
    now: datetime,
    products: Sequence[Product],
    config: GeneratorConfig,
    stores: Sequence[Store] = STORES,
) -> DayRows:
    rows = DayRows()
    fraction = trading_fraction(day, now)
    if fraction == 0.0:
        return rows
    for store in stores:
        traffic = generate_traffic(store, day, config)
        if traffic is None:  # store not open yet
            continue
        visitors = traffic["visitors"]
        rows.traffic.append((store.store_id, day, round(visitors * fraction)))
        for txn in generate_transactions(store, day, visitors, config, products):
            ts = datetime.fromisoformat(txn["txn_ts"])
            if ts > now:
                continue
            rows.transactions.append(
                (txn["txn_id"], txn["store_id"], day, ts, txn["txn_type"], txn["original_txn_id"])
            )
            rows.lines.extend(
                (
                    txn["txn_id"],
                    line["line_no"],
                    line["product_id"],
                    line["quantity"],
                    money(line["unit_price"]),
                    money(line["discount_amount"]),
                    money(line["unit_cost"]),
                )
                for line in txn["lines"]
            )
    return rows


def plan_mutations(
    now: datetime, products: Sequence[dict], config: GeneratorConfig
) -> list[Mutation]:
    """Random master-data changes for one tick; deterministic per (seed, hour)."""
    rng = random.Random(f"{config.seed}|mutations|{now:%Y-%m-%dT%H}")
    active = sorted((p for p in products if not p["is_deleted"]), key=lambda p: p["product_id"])
    deleted = sorted((p for p in products if p["is_deleted"]), key=lambda p: p["product_id"])
    mutations = []
    if active and rng.random() < PRICE_CHANGE_CHANCE:
        product = rng.choice(active)
        step = rng.uniform(*PRICE_STEP) * rng.choice((-1, 1))
        new_price = money(float(product["unit_price"]) * (1 + step))
        mutations.append(Mutation("price", product["product_id"], new_price))
    if len(active) > MIN_ACTIVE_PRODUCTS and rng.random() < DISCONTINUE_CHANCE:
        mutations.append(Mutation("discontinue", rng.choice(active)["product_id"]))
    if deleted and rng.random() < RELAUNCH_CHANCE:
        mutations.append(Mutation("relaunch", rng.choice(deleted)["product_id"]))
    return mutations


# ------------------------------------------------------------------ commands


def migrate(db: PosDatabase) -> list[str]:
    applied = []
    for migration in pending(discover(), db.applied_migrations()):
        db.apply_migration(migration)
        applied.append(f"V{migration.version}__{migration.name}")
    return applied


def sync(
    db: PosDatabase,
    start: date,
    now: datetime,
    config: GeneratorConfig,
    summary: Summary,
    progress: Callable[[str], None] = lambda _: None,
) -> None:
    """Write days in batches: one transaction per BATCH_DAYS days keeps network round trips
    low (Neon is remote), while a failure still only rolls back one batch."""
    products = catalogue(db.products())
    if not products:
        raise RuntimeError("no active products in pos.products; run seed first")
    days = date_range(start, now.date())
    for i in range(0, len(days), BATCH_DAYS):
        batch = days[i : i + BATCH_DAYS]
        rows = DayRows()
        for day in batch:
            planned = plan_day(day, now, products, config)
            rows.traffic += planned.traffic
            rows.transactions += planned.transactions
            rows.lines += planned.lines
        traffic, transactions, lines = db.write_day(rows)
        summary.days += len(batch)
        summary.traffic_rows += traffic
        summary.transactions += transactions
        summary.lines += lines
        progress(
            f"  {batch[0]} .. {batch[-1]}: +{transactions} transactions, +{lines} lines "
            f"({summary.days}/{len(days)} days)"
        )


def seed(
    db: PosDatabase,
    start: date,
    now: datetime,
    config: GeneratorConfig,
    progress: Callable[[str], None] = lambda _: None,
) -> Summary:
    summary = Summary(migrations=migrate(db))
    db.insert_reference([s.to_record() for s in STORES], [p.to_record() for p in PRODUCTS])
    sync(db, start, now, config, summary, progress)
    summary.back_office = db.sync_back_office(now.date())
    return summary


def tick(
    db: PosDatabase,
    now: datetime,
    config: GeneratorConfig,
    progress: Callable[[str], None] = lambda _: None,
) -> Summary:
    summary = Summary(migrations=migrate(db))
    last = db.last_business_date()
    if last is None:
        raise RuntimeError("pos.transactions is empty; run seed first")
    summary.mutations = plan_mutations(now, db.products(), config)
    for mutation in summary.mutations:
        db.apply_mutation(mutation)
    # Re-run the last day too: it may have been written part-way through trading hours.
    sync(db, min(last, now.date()), now, config, summary, progress)
    summary.back_office = db.sync_back_office(now.date())
    return summary
