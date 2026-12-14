"""Step 4: sales, capped by stock on hand; unmet demand is recorded as lost sales.

Per physical store and day: buyers = visitors x conversion (x a small promotion boost); the
members chosen in step 3 are buyers too. Each buyer builds a basket from the store's listed
products (pick weight = popularity x season x local taste x promotion uplift). Every line is
taken from the stock ledger in time order: what the shelf cannot serve is lost demand
(``ctx.data.lost_units`` -> ``inventory.lost_sales`` in step 6).

Online orders (channel ONLINE) are receipts of the virtual store S900, unless a store
fulfils them (click and collect, or ship from store): then ``store_id`` is that store. Their
stock comes from the DC (home store's DC) or the store; ``Txn.stock_location`` says where.

Returns: a share of sales is returned the same day (one full line, refunded at the price
paid) and the units go back on the shelf. A few receipts are deliberately dirty duplicates
without a store (silver-layer expectations).

Phase 12 additions: every receipt gets a payment method (``simulator.sales_ext``); each store
has till voids (line voids, receipt cancellations, no-sale, refunds without receipt, a few
employees far above the rest); about 3 % of online orders are cancelled before they are picked
(``pos.online_order_cancellations``: no receipt, no stock taken, no fulfilment), and an online
order whose basket the stock cannot serve at all is cancelled as OUT_OF_STOCK; the day's web
funnel per device and source is written when the day is over; the discount and markdown value
sold feed the supplier claims (``simulator.rafaksi``).

Today's receipts only appear up to ``now`` (``ctx.visible``), but the whole day is simulated
so stock and numbering do not depend on when the run happens.
"""

from __future__ import annotations

import itertools
from datetime import datetime, time, timedelta
from decimal import Decimal

from simulator import people, rafaksi, sales_ext, schedule
from simulator import reference as ref
from simulator.config import CLOSE_HOUR, ONLINE_STORE_ID, OPEN_HOUR
from simulator.demand import (
    DELIVERY_SHARE,
    LINE_COUNT_WEIGHTS,
    MULTI_UNIT_SHARE,
    base_weight,
)
from simulator.model import DayContext, Line, Txn
from simulator.steps.s03_traffic import WEB_SOURCES

CONVERSION_NOISE = 0.02
RETURN_SHARE = 0.035
BAD_RECORD_RATE = 0.001
SHIP_FROM_STORE_SHARE = 0.15  # of home deliveries
BXGY_SHARE = 0.4  # chance a promoted buy-2-get-1 line takes 3 units
_COUNTS = tuple(n for n, _ in LINE_COUNT_WEIGHTS)
_COUNT_CUM = tuple(itertools.accumulate(w for _, w in LINE_COUNT_WEIGHTS))


class _Day:
    """Per-day lookups shared by the baskets of all locations."""

    def __init__(self, ctx: DayContext) -> None:
        self.ctx = ctx
        self.promos = ctx.world.promo_index(ctx.day)
        self.sellable = [p for p in ref.PRODUCTS if schedule.product_sellable(p, ctx.day)]
        self._weights: dict[tuple[str, str], tuple[list[ref.ProductRef], list[float]]] = {}
        self._promo: dict[tuple[str, str], object] = {}

    def promo_for(self, store_id: str, product_id: str):
        key = (store_id, product_id)
        if key not in self._promo:
            best = None
            for p in self.promos:
                if p.applies(product_id, store_id) and (
                    best is None or p.discount_pct > best.discount_pct
                ):
                    best = p
            self._promo[key] = best
        return self._promo[key]

    def weights(self, taste_store: str, listed_at: str | None):
        """Candidate products and cumulative pick weights. ``listed_at``: only products listed
        in that store (None: the whole sellable range)."""
        key = (taste_store, listed_at or "*")
        if key not in self._weights:
            products, cum, total = [], [], 0.0
            for p in self.sellable:
                if listed_at and not self.ctx.world.listed.get((listed_at, p.product_id)):
                    continue
                w = base_weight(p, taste_store, self.ctx.day)
                promo = self.promo_for(listed_at or taste_store, p.product_id)
                if promo:
                    w *= promo.uplift()
                total += w
                products.append(p)
                cum.append(total)
            self._weights[key] = (products, cum)
        return self._weights[key]


def run(ctx: DayContext) -> None:
    day = _Day(ctx)
    for store in ref.STORES:
        if store.store_id in ctx.data.traffic:
            _store(ctx, day, store)
    _online(ctx, day)
    _publish(ctx)
    if ctx.complete:
        _funnel(ctx)


def _funnel(ctx: DayContext) -> None:
    """``pos.web_sessions_day``: orders placed = completed receipts + cancelled orders."""
    cancelled = len(ctx.data.cancelled)
    placed = len(ctx.data.online_orders) + cancelled
    conversion = {source: conv for source, _, conv in WEB_SOURCES}
    for row in sales_ext.funnel_rows(
        ctx.rng(4, "funnel"), ctx.day, ctx.data.web, conversion, placed, cancelled
    ):
        ctx.out.insert("pos.web_sessions_day", row)


# ------------------------------------------------------------------ baskets


def _timestamps(rng, day, n: int) -> list[datetime]:
    opened = datetime.combine(day, time(OPEN_HOUR))
    seconds = sorted(rng.randrange((CLOSE_HOUR - OPEN_HOUR) * 3600) for _ in range(n))
    return [opened + timedelta(seconds=s) for s in seconds]


def _basket(ctx: DayContext, rng, day: _Day, txn: Txn, products, cum, taste_store: str) -> None:
    """Fill ``txn.lines`` from the stock ledger."""
    n_lines = rng.choices(_COUNTS, cum_weights=_COUNT_CUM)[0]
    wanted: dict[str, int] = {}
    for _ in range(n_lines):
        product = rng.choices(products, cum_weights=cum)[0]
        qty = 2 if rng.random() < MULTI_UNIT_SHARE else 1
        promo = day.promo_for(txn.store_id or ONLINE_STORE_ID, product.product_id)
        if promo and promo.mechanism == "BUY_X_GET_Y" and rng.random() < BXGY_SHARE:
            qty = 3
        wanted[product.product_id] = wanted.get(product.product_id, 0) + qty
    world = ctx.world
    for product_id, qty in wanted.items():
        granted = world.ledger.sell(txn.stock_location, product_id, qty)
        if granted < qty:
            key = (txn.store_id or ONLINE_STORE_ID, product_id)
            ctx.data.lost_units[key] = ctx.data.lost_units.get(key, 0) + qty - granted
        if not granted:
            continue
        product = ref.PRODUCT_BY_ID[product_id]
        price = world.shelf.get(product_id) or schedule.shelf_price(product, ctx.day)[0]
        cost = schedule.list_price(product, ctx.day)[1]
        promo = day.promo_for(txn.store_id or ONLINE_STORE_ID, product_id)
        discount, promo_id = Decimal("0.00"), None
        if promo and promo.mechanism == "PCT_OFF":
            discount = schedule.money(granted * price * promo.discount_pct / 100)
            promo_id = promo.promo_id
        elif promo and granted >= 3:
            discount = schedule.money((granted // 3) * price)
            promo_id = promo.promo_id
        txn.lines.append(
            Line(len(txn.lines) + 1, product_id, granted, price, discount, cost, promo_id)
        )


def _finish_day(ctx: DayContext, rng, sales: list[Txn], prefix: str) -> list[Txn]:
    """Returns and dirty duplicates for the sales of one location."""
    result = list(sales)
    returns = 0
    for sale in sales:
        if not sale.lines:
            continue
        if rng.random() < RETURN_SHARE:
            returns += 1
            line = rng.choice(sale.lines)
            closing = datetime.combine(sale.day, time(CLOSE_HOUR))
            ts = min(closing, sale.ts + timedelta(minutes=rng.randrange(10, 240)))
            ret = Txn(
                f"{prefix}-R{returns:05d}",
                sale.store_id,
                sale.day,
                ts,
                "RETURN",
                sale.channel,
                sale.customer_id,
                sale.txn_id,
                None,
                sale.stock_location,
                lines=[
                    Line(
                        1,
                        line.product_id,
                        line.quantity,
                        line.unit_price,
                        line.discount_amount,
                        line.unit_cost,
                        line.promo_id,
                    )
                ],
            )
            ctx.world.ledger.restock_return(sale.stock_location, line.product_id, line.quantity)
            result.append(ret)
        if sale.channel == "STORE" and rng.random() < BAD_RECORD_RATE:
            bad = Txn(
                sale.txn_id.replace("-S", "-X"),
                None,
                sale.day,
                sale.ts,
                "SALE",
                "STORE",
                None,
                None,
                None,
                None,
                invalid=True,
                lines=list(sale.lines),
            )
            result.append(bad)
    return result


def _store(ctx: DayContext, day: _Day, store: ref.StoreRef) -> None:
    rng = ctx.rng(4, store.store_id)
    visitors = ctx.data.traffic[store.store_id]
    boost = 1 + min(0.25, 0.03 * sum(1 for p in day.promos if p.applies_anywhere(store.store_id)))
    conversion = min(0.6, max(0.05, rng.gauss(store.base_conversion, CONVERSION_NOISE))) * boost
    members = ctx.data.member_visits.get(store.store_id, [])
    n = max(round(visitors * conversion), len(members))
    customers: list[str | None] = [*members, *[None] * (n - len(members))]
    rng.shuffle(customers)
    products, cum = day.weights(store.store_id, store.store_id)
    sales = []
    for seq, (ts, customer) in enumerate(
        zip(_timestamps(rng, ctx.day, n), customers, strict=True), 1
    ):
        txn = Txn(
            f"{store.store_id}-{ctx.day:%Y%m%d}-S{seq:05d}",
            store.store_id,
            ctx.day,
            ts,
            "SALE",
            "STORE",
            customer,
            stock_location=store.store_id,
        )
        _basket(ctx, rng, day, txn, products, cum, store.store_id)
        sales.append(txn)
    _voids(ctx, day, store, len(sales), products, cum)
    _record(ctx, _finish_day(ctx, rng, sales, f"{store.store_id}-{ctx.day:%Y%m%d}"))


def _voids(ctx: DayContext, day: _Day, store, receipts: int, products, cum) -> None:
    world = ctx.world

    def price_of(product_id: str) -> Decimal:
        return (
            world.shelf.get(product_id)
            or schedule.shelf_price(ref.PRODUCT_BY_ID[product_id], ctx.day)[0]
        )

    rows = sales_ext.void_rows(
        ctx.rng(4, "voids", store.store_id),
        store.store_id,
        ctx.day,
        receipts,
        lambda r: r.choices(products, cum_weights=cum)[0].product_id,
        price_of,
    )
    for row in rows:
        if ctx.visible(row[3]):
            ctx.out.insert("pos.voids", row)


def _online(ctx: DayContext, day: _Day) -> None:
    rng = ctx.rng(4, ONLINE_STORE_ID)
    members = ctx.data.online_members
    n = max(ctx.data.online_target, len(members))
    if not n:
        return
    customers: list[str | None] = [*members, *[None] * (n - len(members))]
    rng.shuffle(customers)
    open_stores = [s for s in ref.STORES if schedule.store_open(s, ctx.day)]
    member_home = people.member_by_id()
    sales = []
    for seq, (ts, customer) in enumerate(
        zip(_timestamps(rng, ctx.day, n), customers, strict=True), 1
    ):
        home = ref.STORE_BY_ID[member_home[customer].home_store_id] if customer else None
        if home is None or not schedule.store_open(home, ctx.day):
            home = rng.choices(open_stores, weights=[s.base_traffic for s in open_stores])[0]
        click_collect = rng.random() >= DELIVERY_SHARE
        from_store = click_collect or rng.random() < SHIP_FROM_STORE_SHARE
        selling = home.store_id if from_store else ONLINE_STORE_ID
        location = home.store_id if from_store else home.dc_id
        txn = Txn(
            f"WEB-{ctx.day:%Y%m%d}-S{seq:05d}",
            selling,
            ctx.day,
            ts,
            "SALE",
            "ONLINE",
            customer,
            fulfillment_type="CLICK_COLLECT" if click_collect else "DELIVERY",
            stock_location=location,
        )
        products, cum = day.weights(ONLINE_STORE_ID, home.store_id if from_store else None)
        crng = ctx.rng(4, "cancel", seq)  # own stream: the other orders are not affected
        reason = sales_ext.cancel_reason(crng)
        if reason:  # cancelled before picking: no stock is taken, no receipt exists
            _cancel(ctx, crng, txn, reason, products, cum)
            continue
        _basket(ctx, rng, day, txn, products, cum, ONLINE_STORE_ID)
        if not txn.lines:  # nothing the stock could serve
            _cancel(ctx, crng, txn, "OUT_OF_STOCK", [], [])
            continue
        sales.append(txn)
    result = _finish_day(ctx, rng, sales, f"WEB-{ctx.day:%Y%m%d}")
    _record(ctx, result)
    ctx.data.online_orders += [
        t for t in result if t.txn_type == "SALE" and t.lines and t.channel == "ONLINE"
    ]


def _cancel(ctx: DayContext, rng, txn: Txn, reason: str, products, cum) -> None:
    """Record a cancelled online order; its basket is what the customer wanted (priced at the
    shelf, stock is not touched)."""
    units, value = 0, Decimal("0.00")
    if products:
        for _ in range(rng.choices(_COUNTS, cum_weights=_COUNT_CUM)[0]):
            product = rng.choices(products, cum_weights=cum)[0]
            quantity = 2 if rng.random() < MULTI_UNIT_SHARE else 1
            price = (
                ctx.world.shelf.get(product.product_id) or schedule.shelf_price(product, ctx.day)[0]
            )
            units, value = units + quantity, value + price * quantity
    ctx.data.cancelled.append(
        (
            txn.txn_id,
            txn.store_id,
            ctx.day,
            txn.ts,
            sales_ext.cancelled_at(rng, txn.ts, reason),
            reason,
            txn.customer_id,
            txn.fulfillment_type,
            sales_ext.payment_method(txn.txn_id, ctx.day, online=True),
            units,
            value,
        )
    )


# ------------------------------------------------------------------ output


def _record(ctx: DayContext, txns: list[Txn]) -> None:
    for txn in txns:
        if not txn.lines or not ctx.visible(txn.ts):
            continue
        ctx.data.txns.append(txn)


def _publish(ctx: DayContext) -> None:
    world, out = ctx.world, ctx.out
    month = schedule.month_start(ctx.day)
    for order in ctx.data.cancelled:
        if ctx.visible(order[4]):
            out.insert("pos.online_order_cancellations", order)
    for txn in ctx.data.txns:
        # a refund goes back the way the sale was paid
        paid_as = txn.original_txn_id or txn.txn_id
        method = sales_ext.payment_method(paid_as, ctx.day, txn.channel == "ONLINE")
        out.insert(
            "pos.transactions",
            (
                txn.txn_id,
                txn.store_id,
                txn.day,
                txn.ts,
                txn.txn_type,
                txn.original_txn_id,
                txn.channel,
                txn.customer_id,
                txn.fulfillment_type,
                method,
            ),
        )
        for line in txn.lines:
            out.insert(
                "pos.transaction_lines",
                (
                    txn.txn_id,
                    line.line_no,
                    line.product_id,
                    line.quantity,
                    line.unit_price,
                    line.discount_amount,
                    line.unit_cost,
                    line.promo_id,
                ),
            )
        if txn.invalid:
            continue
        sign = 1 if txn.txn_type == "SALE" else -1
        for line in txn.lines:
            rafaksi.book_line(
                world, line.product_id, ctx.day, line.promo_id, line.discount_amount,
                line.unit_price, line.quantity, sign,
            )  # fmt: skip
        world.net_sales[(txn.store_id, month)] += txn.net
        if txn.customer_id and txn.txn_type == "SALE":
            world.member_txns[txn.customer_id].append((ctx.day, txn.txn_id))
