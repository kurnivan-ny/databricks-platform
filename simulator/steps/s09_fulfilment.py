"""Step 9: online fulfilment lifecycle (``scm.fulfillment_orders``).

One row for every online order (home delivery and click and collect): ``fulfilled_from`` is
the DC or store whose stock step 4 took, ``promised_at`` is 24 h after the order, and the
picked / shipped / delivered (or collected) times come from ``scm.Fulfilment``; a slice of
orders is picked late and misses the promise. Rows are updated until the order is done; the
stock was already taken in step 4 (``SALE`` at the DC or store).
"""

from __future__ import annotations

from simulator.model import DayContext
from simulator.scm import Fulfilment


def run(ctx: DayContext) -> None:
    world, cutoff = ctx.world, ctx.cutoff
    for txn in ctx.data.online_orders:
        if ctx.visible(txn.ts):
            world.fulfil[txn.txn_id] = Fulfilment(
                txn.txn_id, txn.ts, txn.fulfillment_type, txn.stock_location
            )
    for order_id in sorted(world.fulfil):
        order = world.fulfil[order_id]
        ctx.out.upsert("scm.fulfillment_orders", order.row(cutoff))
        if order.delivered_at <= cutoff:
            del world.fulfil[order_id]
