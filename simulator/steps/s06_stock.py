"""Step 6: stock movements of the day, shrink and damage, weekly cycle counts, stock on hand.

* Shrink (theft, loss) and damage: store level, about 1.25 % and 0.4 % of the units sold,
  as SHRINK / DAMAGE movements (one row per store, product and day).
* Cycle counts: every store counts one weekday a week, a quarter of its range each time
  (``inventory.stock_counts``); about 3 in 10 counted lines differ (mostly missing units) and
  the difference is booked as a COUNT_ADJ movement (``source_ref`` = ``count_id``).
* ``persist`` turns what the ledger recorded into rows: SALE / RETURN as one row per location,
  product and day, every other movement as the step that made it described it, the touched
  ``stock_on_hand`` rows, and the day's lost sales. It is safe to call more than once a day; the
  engine calls it again after step 12 so movements of steps 7-10 are never lost. Nothing is
  written for a day that is not over (``ctx.complete``): those rows are day aggregates.
* Scrap (phase 12): perishable stock that expires is thrown away, a SCRAP movement per location,
  product and day (``simulator.perishables``: probability by days of cover and shelf life).
  Every Monday ``inventory.expiry_checks`` records the units about to expire.
"""

from __future__ import annotations

from simulator import perishables, schedule, terms
from simulator import reference as ref
from simulator.config import START_DATE
from simulator.model import DayContext

CHARGED_BACK = ("SHRINK", "DAMAGE", "SCRAP")  # of consignment products: charged to the supplier
SHRINK_RATE, DAMAGE_RATE = 0.0125, 0.004  # of units sold
COUNT_DIFF_CHANCE = 0.28
COUNT_DIFFS = (-3, -2, -1, -1, -1, 1, 1, 2)


def persist(ctx: DayContext) -> None:
    if not ctx.complete:
        return
    ledger, out, day = ctx.world.ledger, ctx.out, ctx.day
    moves, touched = ledger.drain(day)
    charged: dict[tuple[str, str], int] = {}
    for move in moves:
        out.insert("inventory.stock_movements", move.as_row())
        if move.movement_type in CHARGED_BACK and terms.is_consignment(move.product_id):
            key = (move.product_id, move.movement_type)
            charged[key] = charged.get(key, 0) - move.quantity
    for (product, movement_type), units in sorted(charged.items()):
        cost = schedule.list_price(ref.PRODUCT_BY_ID[product], day)[1]
        supplier = ref.BRAND_BY_ID[ref.PRODUCT_BY_ID[product].brand_id].supplier_id
        out.insert(
            "inventory.consignment_chargebacks",
            (day, supplier, product, movement_type, units, schedule.money(cost * units)),
        )
    for location, product in touched:
        key = (location, product)
        out.upsert(
            "inventory.stock_on_hand",
            (location, product, ledger.qty[key], ledger.on_order.get(key, 0), day),
        )
    saved = ctx.data.saved_units
    for (store, product), units in sorted(ctx.data.lost_units.items()):
        if units > 0:
            out.insert(
                "inventory.lost_sales", (store, product, day, units, saved.get((store, product), 0))
            )
    ctx.data.lost_units.clear()
    saved.clear()


def run(ctx: DayContext) -> None:
    if ctx.complete:
        _shrink(ctx)
        _scrap(ctx)
        _cycle_counts(ctx)
        if ctx.day.weekday() == 0:
            _expiry_checks(ctx)
    persist(ctx)


def _shrink(ctx: DayContext) -> None:
    ledger, day = ctx.world.ledger, ctx.day
    rng = ctx.rng(6, "shrink")
    for (location, product), units in sorted(ledger.sold_today().items()):
        if location not in ref.STORE_BY_ID:
            continue
        for movement_type, rate in (("SHRINK", SHRINK_RATE), ("DAMAGE", DAMAGE_RATE)):
            if rng.random() < units * rate:
                ledger.remove(location, product, 1, movement_type, f"{day:%Y%m%d}")


def _perishable_keys(ctx: DayContext) -> list[tuple[str, str]]:
    return sorted(k for k in ctx.world.ledger.qty if perishables.is_perishable(k[1]))


def _scrap(ctx: DayContext) -> None:
    ledger, day = ctx.world.ledger, ctx.day
    streams: dict[str, object] = {}
    for location, product in _perishable_keys(ctx):
        on_hand = ledger.on_hand(location, product)
        if on_hand <= 0:
            continue
        rng = streams.setdefault(location, ctx.rng(6, "scrap", location))
        expected = perishables.scrap_expected(
            on_hand,
            ledger.avg_daily_sales(location, product),
            ref.PRODUCT_BY_ID[product].shelf_life_days,
            is_dc=location in ref.DC_BY_ID,
        )
        units = perishables.scrap_units(rng, expected)
        if units:
            ledger.remove(location, product, units, "SCRAP", f"{day:%Y%m%d}")


def _expiry_checks(ctx: DayContext) -> None:
    ledger, day = ctx.world.ledger, ctx.day
    for location, product in _perishable_keys(ctx):
        on_hand = ledger.on_hand(location, product)
        if on_hand <= 0:
            continue
        is_dc = location in ref.DC_BY_ID
        if not is_dc and not schedule.store_open(ref.STORE_BY_ID[location], day):
            continue
        in_7, in_30, earliest = perishables.near_expiry(
            on_hand,
            ledger.avg_daily_sales(location, product),
            ref.PRODUCT_BY_ID[product].shelf_life_days,
            day,
        )
        ctx.out.insert(
            "inventory.expiry_checks",
            ("DC" if is_dc else "STORE", location, product, day, in_7, in_30, earliest),
        )


def _cycle_counts(ctx: DayContext) -> None:
    day, world = ctx.day, ctx.world
    week = (day - START_DATE).days // 7
    for store in ref.STORES:
        if not schedule.store_open(store, day) or day.weekday() != int(store.store_id[1:]) % 6:
            continue
        rng = ctx.rng(6, "count", store.store_id)
        listed = [
            p for p in ref.PRODUCTS
            if world.listed.get((store.store_id, p.product_id)) and schedule.product_sellable(p, day)  # noqa: E501
        ]  # fmt: skip
        for index, product in enumerate(listed):
            if index % 4 != week % 4:
                continue
            system = world.ledger.on_hand(store.store_id, product.product_id)
            diff = rng.choice(COUNT_DIFFS) if rng.random() < COUNT_DIFF_CHANCE else 0
            diff = max(diff, -system)
            count_id = f"CNT-{day:%Y%m%d}-{store.store_id}-{product.product_id}"
            ctx.out.insert(
                "inventory.stock_counts",
                (count_id, store.store_id, product.product_id, day, system, system + diff),
            )
            if diff > 0:
                world.ledger.receive(
                    store.store_id, product.product_id, diff, "COUNT_ADJ", count_id
                )
            elif diff < 0:
                world.ledger.remove(
                    store.store_id, product.product_id, -diff, "COUNT_ADJ", count_id
                )
