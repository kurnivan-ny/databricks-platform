"""Step 7: replenishment. Stores order from their DC (``scm.store_orders``, reason REPLENISH).

Each store reviews three days a week (Mon/Wed/Fri or Tue/Thu/Sat). For every listed product
the inventory position (on hand + on order) is compared with the reorder point: demand rate x
(lead time + review period + safety days). Below it, the store orders up to ``TARGET_COVER``
days of demand (2 weeks), rounded up to ``case_size``. The demand rate is the larger of the
ledger's 28-day average and 70 % of the model's expected demand (so new lines and stock-outs,
which hide demand, still order). The order becomes a delivery order handled in step 8;
``ledger.on_order`` is kept up to date and cleared at the store goods receipt.

Not modelled: ``reason = 'ONLINE'`` store orders (online demand is served from DC stock or
from the store's own stock directly).
"""

from __future__ import annotations

import math
from datetime import datetime, time, timedelta

from simulator import reference as ref
from simulator import schedule
from simulator.demand import expected_daily_units
from simulator.model import DayContext
from simulator.scm import DeliveryOrder, DoLine, pick_transporter, plan_delivery

LEAD_DAYS, REVIEW_DAYS, SAFETY_DAYS = 3.0, 2.3, 1.5
TARGET_COVER = 14.0
EXPECTED_SHARE = 0.7


def review_weekdays(store_id: str) -> tuple[int, ...]:
    return (0, 2, 4) if int(store_id[1:]) % 2 else (1, 3, 5)


def round_up(quantity: int, case_size: int) -> int:
    return math.ceil(quantity / case_size) * case_size


def run(ctx: DayContext) -> None:
    day, world = ctx.day, ctx.world
    for store in ref.STORES:
        if not schedule.store_open(store, day) or day.weekday() not in review_weekdays(
            store.store_id
        ):
            continue
        sid = store.store_id
        wanted = []
        for product in ref.PRODUCTS:
            pid = product.product_id
            if not world.listed.get((sid, pid)) or not schedule.product_sellable(product, day):
                continue
            rate = max(
                world.ledger.avg_daily_sales(sid, pid),
                EXPECTED_SHARE * expected_daily_units(sid, pid, day),
            )
            position = world.ledger.on_hand(sid, pid) + world.ledger.on_order.get((sid, pid), 0)
            if rate > 0 and position < rate * (LEAD_DAYS + REVIEW_DAYS + SAFETY_DAYS):
                need = math.ceil(rate * TARGET_COVER - position)
                wanted.append((pid, round_up(max(need, 1), product.case_size)))
        if not wanted:
            continue
        rng = ctx.rng(7, sid)
        ordered_at = datetime.combine(day, time(16)) + timedelta(minutes=rng.randrange(0, 120))
        order = DeliveryOrder(
            f"DO{day:%y%m%d}-{sid}", f"STO{day:%y%m%d}-{sid}", sid, store.dc_id,
            pick_transporter(store, f"{sid}-{day}"), ordered_at,
            [DoLine(i, pid, qty) for i, (pid, qty) in enumerate(wanted, start=1)],
        )  # fmt: skip
        plan_delivery(order)
        world.dos[order.do_id] = order
        for line in order.lines:
            world.ledger.add_on_order(sid, line.product_id, line.ordered)
        if ctx.visible(ordered_at):
            ctx.out.upsert(
                "scm.store_orders",
                (order.sto_id, sid, order.dc_id, ordered_at.replace(microsecond=0), "REPLENISH"),
            )
