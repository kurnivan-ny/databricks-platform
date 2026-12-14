"""Step 2: prices, promotions, markdowns and assortment.

* ``merch.price_history``: a row whenever a product's shelf price changes (list price change
  or seasonal markdown start/end). Sales use ``world.shelf``.
* ``merch.promotions`` / ``promotion_items``: new promotions start on Mondays (about 0.6 a
  week, more in the peak season).
* ``merch.assortment``: every store lists most products; now and then one product is
  delisted or listed again. A newly listed pair gets opening stock in the ledger.
* Phase 12: every Monday three competitors' prices per product (``merch.competitor_prices``),
  and the month's open-to-buy budget per category (``merch.otb_plan``, once per month).
"""

from __future__ import annotations

import math
from datetime import timedelta
from decimal import Decimal

from simulator import planning, schedule
from simulator import reference as ref
from simulator.demand import Promo, expected_daily_units, expected_dc_daily_units
from simulator.model import DayContext
from simulator.rng import make_rng

PROMO_THEMES = ("Weekend Deal", "Fresh Start", "Season Pick", "Member Special", "Flash Offer")
PCT_CHOICES = (10, 15, 20, 25, 30)
OPENING_COVER_DAYS = 21
DC_OPENING_COVER_DAYS = 35


def initial_listing(store: ref.StoreRef, product: ref.ProductRef) -> bool:
    """Bigger stores list more of the range: the smallest drop their slowest sellers."""
    area = store.selling_area_m2 or 10_000
    skip = 0 if area >= 900 else (4 if area >= 600 else 8)
    if not skip:
        return True
    rng = make_rng("assortment", store.store_id)
    ranked = sorted(
        ref.PRODUCTS, key=lambda p: (p.popularity * rng.uniform(0.7, 1.3), p.product_id)
    )
    return product.product_id not in {p.product_id for p in ranked[:skip]}


def run(ctx: DayContext) -> None:
    _prices(ctx)
    _promotions(ctx)
    _assortment(ctx)
    _competitors(ctx)
    _otb(ctx)


def _competitors(ctx: DayContext) -> None:
    if ctx.day.weekday() != 0:
        return
    for product in ref.PRODUCTS:
        if not schedule.product_sellable(product, ctx.day):
            continue
        for competitor, price in planning.competitor_prices(product, ctx.day):
            ctx.out.insert(
                "merch.competitor_prices", (ctx.day, product.product_id, competitor, price)
            )


def _otb(ctx: DayContext) -> None:
    """The plan of the current month, on the first of the month and once per run (the rows are
    insert-only: what exists is kept)."""
    if ctx.day.day != 1 and ctx.world.otb_synced:
        return
    ctx.world.otb_synced = True
    month = schedule.month_start(ctx.day)
    for category in planning.CATEGORIES:
        ctx.out.insert("merch.otb_plan", (category, month, planning.otb_budget(category, month)))


def _prices(ctx: DayContext) -> None:
    day, world = ctx.day, ctx.world
    for product in ref.PRODUCTS:
        if not schedule.product_visible(product, day):
            continue
        price, reason = schedule.shelf_price(product, day)
        if world.shelf.get(product.product_id) != price:
            ctx.out.insert("merch.price_history", (product.product_id, day, price, reason))
            world.shelf[product.product_id] = price


def _promotions(ctx: DayContext) -> None:
    day, out = ctx.day, ctx.out
    if day.weekday() != 0:
        return
    rng = ctx.rng(2, "promo")
    weights = (0.35, 0.45, 0.20) if schedule.is_peak(day) else (0.52, 0.40, 0.08)
    sellable = [p for p in ref.PRODUCTS if schedule.product_sellable(p, day)]
    stores = [s for s in ref.STORES if schedule.store_open(s, day)]
    for n in range(rng.choices((0, 1, 2), weights=weights)[0]):
        promo_id = f"PR{day:%y%m%d}{'AB'[n]}"
        if rng.random() < 0.75:
            mechanism, pct = "PCT_OFF", Decimal(rng.choice(PCT_CHOICES))
        else:
            mechanism, pct = "BUY_X_GET_Y", Decimal("33.33")  # buy 2 get 1 free
        end = day + timedelta(days=rng.choice((6, 9, 13)))
        funding = Decimal(rng.choice((0, 20, 40, 50)))
        products = rng.sample(sellable, rng.randrange(3, 7))
        scope: list[str | None] = [None]
        if rng.random() > 0.6:
            scope = [s.store_id for s in rng.sample(stores, min(len(stores), rng.randrange(2, 4)))]
        name = f"{rng.choice(PROMO_THEMES)} {day:%b %Y}"
        promo = Promo(promo_id, name, mechanism, pct, day, end, funding)
        for p in products:
            for store_id in scope:
                promo.items.add((p.product_id, store_id))
        ctx.world.promos[promo_id] = promo
        out.upsert("merch.promotions", (promo_id, name, mechanism, pct, day, end, funding))
        for product_id, store_id in sorted(promo.items, key=lambda i: (i[0], i[1] or "")):
            out.insert(
                "merch.promotion_items",
                (f"{promo_id}:{product_id}:{store_id or 'ALL'}", promo_id, product_id, store_id),
            )


def _assortment(ctx: DayContext) -> None:
    day, world = ctx.day, ctx.world
    # new store / product pairs: list them and give them opening stock
    for store in ref.ALL_STORES:
        if not schedule.store_visible(store, day):
            continue
        for product in ref.PRODUCTS:
            if (
                not schedule.product_visible(product, day)
                or (store.store_id, product.product_id) in world.listed
            ):
                continue
            listed = store.is_online or initial_listing(store, product)
            _set_listing(
                ctx,
                store.store_id,
                product,
                listed,
                max(store.open_date, product.launch_date),
                None,
            )
    _open_dcs(ctx)

    # now and then a range change in one physical store
    rng = ctx.rng(2, "assortment")
    open_stores = [s for s in ref.STORES if schedule.store_open(s, day)]
    if open_stores and rng.random() < 0.05:
        store = rng.choice(open_stores)
        product = rng.choice([p for p in ref.PRODUCTS if schedule.product_sellable(p, day)])
        key = (store.store_id, product.product_id)
        listed_now = [k for k, v in world.listed.items() if v and k[0] == store.store_id]
        row = ctx.out.known.get("merch.assortment", {}).get(key)
        if row and day in (row[3], row[4]):
            return  # today's change is already applied (a re-run must not toggle it back)
        if world.listed.get(key):
            if len(listed_now) > 24:
                _set_listing(ctx, key[0], product, False, None, day)
        elif key in world.listed:
            _set_listing(ctx, key[0], product, True, day, None)


def _set_listing(ctx, store_id, product, listed, listed_from, delisted_at) -> None:
    world = ctx.world
    ctx.out.upsert(
        "merch.assortment",
        (store_id, product.product_id, listed, listed_from, delisted_at),
    )
    world.listed[(store_id, product.product_id)] = listed
    if listed and store_id != "S900" and not world.ledger.has(store_id, product.product_id):
        opens = max(ctx.day, product.launch_date, ref.STORE_BY_ID[store_id].open_date)
        daily = expected_daily_units(store_id, product.product_id, opens)
        qty = max(6, math.ceil(daily * OPENING_COVER_DAYS))
        world.ledger.receive(
            store_id, product.product_id, qty, "OPENING", f"{store_id}:{product.product_id}"
        )


def _open_dcs(ctx: DayContext) -> None:
    """A DC carries every visible product from the day the product is created."""
    world = ctx.world
    for product in ref.PRODUCTS:
        if not schedule.product_visible(product, ctx.day):
            continue
        for dc in ref.DCS:
            if world.ledger.has(dc.dc_id, product.product_id):
                continue
            daily = expected_dc_daily_units(
                dc.dc_id, product.product_id, max(ctx.day, product.launch_date)
            )
            qty = max(24, math.ceil(daily * DC_OPENING_COVER_DAYS))
            world.ledger.receive(
                dc.dc_id, product.product_id, qty, "OPENING", f"{dc.dc_id}:{product.product_id}"
            )
