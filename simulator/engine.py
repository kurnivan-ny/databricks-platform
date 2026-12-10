"""The daily loop: run the 12 steps for every business day, write in batches.

* ``seed``  migrate, then every day from ``start`` up to ``now`` (backfill; on a database that
            already has days it resumes at the last day, like ``tick``).
* ``tick``  migrate, then the days since the last day with traffic up to ``now`` (the last day
            again too: it may have been written part-way through trading hours).

Everything is idempotent: the steps are deterministic per (day, step), the World is loaded as
of the first day of the run, and rows are written with ``ON CONFLICT`` (insert-only tables
``DO NOTHING``, mutable ones update only when a value changed). Times are naive UTC.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING

from simulator.config import BATCH_DAYS, CLOSE_HOUR, OPEN_HOUR
from simulator.migrations import discover, pending
from simulator.model import DayContext
from simulator.steps import STEPS
from simulator.steps.s06_stock import persist
from simulator.tables import Out
from simulator.world import World

if TYPE_CHECKING:
    from simulator.db import Postgres


@dataclass
class Summary:
    days: int = 0
    migrations: list[str] = field(default_factory=list)
    rows: dict[str, int] = field(default_factory=dict)  # rows inserted or changed per table


def date_range(start: date, end: date) -> list[date]:
    """Inclusive list of dates (empty if end < start)."""
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def trading_fraction(day: date, now: datetime) -> float:
    """Share of the day's opening hours that has elapsed at ``now``."""
    if day < now.date():
        return 1.0
    if day > now.date():
        return 0.0
    opened, closed = datetime.combine(day, time(OPEN_HOUR)), datetime.combine(day, time(CLOSE_HOUR))
    return min(1.0, max(0.0, (now - opened).total_seconds() / (closed - opened).total_seconds()))


def migrate(db: Postgres) -> list[str]:
    applied = []
    for migration in pending(discover(), db.applied_migrations()):
        db.apply_migration(migration)
        applied.append(f"V{migration.version}__{migration.name}")
    return applied


def simulate_day(world: World, out: Out, day: date, now: datetime, is_last: bool) -> DayContext:
    """Run the 12 steps of one day against ``world``, queueing rows in ``out``."""
    fraction = trading_fraction(day, now)
    ctx = DayContext(day, now, world, out, is_last, complete=fraction >= 1.0, fraction=fraction)
    for step in STEPS:
        step.run(ctx)
    persist(ctx)  # movements added by steps 7-10 (idempotent)
    if ctx.complete:
        world.ledger.close_day()
    return ctx


def run_days(
    db: Postgres,
    start: date,
    now: datetime,
    summary: Summary,
    progress: Callable[[str], None] = lambda _: None,
) -> None:
    days = [d for d in date_range(start, now.date()) if trading_fraction(d, now) > 0]
    if not days:
        return
    world = World.load(db, days[0])
    out = Out(world.known)
    for i in range(0, len(days), BATCH_DAYS):
        batch = days[i : i + BATCH_DAYS]
        for day in batch:
            simulate_day(world, out, day, now, is_last=day == days[-1])
        for table, n in db.flush(out).items():
            summary.rows[table] = summary.rows.get(table, 0) + n
        summary.days += len(batch)
        progress(f"  {batch[0]} .. {batch[-1]} ({summary.days}/{len(days)} days)")


def seed(
    db: Postgres, start: date, now: datetime, progress: Callable[[str], None] = lambda _: None
) -> Summary:
    summary = Summary(migrations=migrate(db))
    last = db.query("SELECT max(business_date) FROM pos.store_traffic")[0][0]
    if last is not None and last >= start:
        # Already seeded: resume at the last day instead of re-simulating history against
        # state that has moved on (that would write rows the first run never wrote).
        progress(f"  already seeded up to {last}: resuming there")
        start = last
    run_days(db, start, now, summary, progress)
    return summary


def tick(db: Postgres, now: datetime, progress: Callable[[str], None] = lambda _: None) -> Summary:
    summary = Summary(migrations=migrate(db))
    last = db.query("SELECT max(business_date) FROM pos.store_traffic")[0][0]
    if last is None:
        raise RuntimeError("pos.store_traffic is empty; run seed first")
    run_days(db, min(last, now.date()), now, summary, progress)
    return summary
