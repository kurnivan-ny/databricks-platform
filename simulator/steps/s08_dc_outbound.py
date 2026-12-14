"""Step 8: DC outbound. Moves every delivery order along its timeline.

For each order in flight, the stages whose time has come (``scm.plan_delivery``) are applied:
an ``scm.outbound_events`` row per stage (1 STO .. 11 store receipt), pick quantities limited by
DC stock (stage 4), goods issue ``DC_ISSUE`` (stage 8, ``source_ref = do_id``), the transporter's
arrival delay (stage 10), the store goods receipt ``RECEIPT`` (stage 11, ``source_ref = do_id``)
with occasional shortage, damage, over-delivery or mismatch recorded in ``scm.store_feedback``,
and the proof of delivery a day or two later (stage 12). ``scm.delivery_orders`` and ``do_lines``
are updated as the quantities become known.

Phase 12: when a day is over, the orders issued that day are put on trucks (``simulator.trucks``:
``scm.truck_trips`` and ``scm.truck_trip_stops``, one trip per DC, day and transporter or more
if the load does not fit one vehicle).
"""

from __future__ import annotations

from simulator import reference as ref
from simulator import trucks
from simulator.model import DayContext
from simulator.rng import make_rng
from simulator.scm import POD_STEP, DeliveryOrder, transport_cost

SHORTAGE, DAMAGED, OVER, MISMATCH = 0.025, 0.035, 0.04, 0.05  # cumulative chance per line


def run(ctx: DayContext) -> None:
    world = ctx.world
    for do_id in sorted(world.dos):
        order = world.dos[do_id]
        _advance(ctx, order)
        _write(ctx, order)
        if POD_STEP in order.applied:
            del world.dos[do_id]
    if ctx.complete:
        trips, stops = trucks.build_trips(ctx.day, ctx.data.issued_orders)
        for row in trips:
            ctx.out.insert("scm.truck_trips", row)
        for row in stops:
            ctx.out.insert("scm.truck_trip_stops", row)


def _advance(ctx: DayContext, order: DeliveryOrder) -> None:
    cutoff, ledger = ctx.cutoff, ctx.world.ledger
    for step in sorted(order.plan):
        if step in order.applied:
            continue
        ts = order.plan[step]
        if ts > cutoff:
            break
        order.applied.add(step)
        if step != POD_STEP:
            ctx.out.insert(
                "scm.outbound_events",
                (f"{order.do_id}-{step:02d}", order.do_id, step, ts.replace(microsecond=0)),
            )
        if step == 4:  # pick: limited by what the DC has
            for line in order.lines:
                line.picked = min(
                    line.ordered, max(0, ledger.on_hand(order.dc_id, line.product_id))
                )
        elif step == 8:  # goods issue
            ctx.data.issued_orders.append(order)
            for line in order.lines:
                line.shipped = (
                    ledger.remove(
                        order.dc_id, line.product_id, line.picked, "DC_ISSUE", order.do_id
                    )
                    if line.picked
                    else 0
                )
                if line.shipped:
                    brand = ref.PRODUCT_BY_ID[line.product_id].brand_id
                    key = (order.dc_id, "OUTBOUND", brand)
                    ctx.data.dc_units[key] = ctx.data.dc_units.get(key, 0) + line.shipped
            order.transport_cost = transport_cost(order, sum(x.shipped or 0 for x in order.lines))
        elif step == 11:  # store goods receipt
            _receive(ctx, order)


def _receive(ctx: DayContext, order: DeliveryOrder) -> None:
    ledger = ctx.world.ledger
    for line in order.lines:
        rng = make_rng("goods-receipt", order.do_id, line.line_no)
        shipped = line.shipped or 0
        line.received = shipped
        u = rng.random()
        kind, qty = None, 0
        if shipped and u < MISMATCH:
            if u < SHORTAGE:
                kind, qty = "SHORTAGE", rng.randint(1, max(1, shipped // 4))
            elif u < DAMAGED:
                kind, qty = "DAMAGED", rng.randint(1, max(1, shipped // 5))
            elif u < OVER:
                kind, qty = "OVER", rng.randint(1, 2)
            else:
                kind, qty = "MISMATCH", rng.randint(1, 2)
            qty = min(qty, shipped) if kind != "OVER" else qty
            line.received = shipped + qty if kind == "OVER" else shipped - qty
            ctx.out.insert(
                "scm.store_feedback",
                (f"FB-{order.do_id}-{line.line_no}", order.do_id, line.product_id, kind, qty),
            )
        if line.received:
            ledger.receive(order.store_id, line.product_id, line.received, "RECEIPT", order.do_id)
        ledger.add_on_order(order.store_id, line.product_id, -line.ordered)


def _write(ctx: DayContext, order: DeliveryOrder) -> None:
    if 2 not in order.applied:  # the delivery order exists from its release
        return
    plan, done = order.plan, order.applied

    def when(step: int):
        return plan[step].replace(microsecond=0) if step in done else None

    ctx.out.upsert(
        "scm.delivery_orders",
        (order.do_id, order.sto_id, order.transporter_id, order.eta.replace(microsecond=0),
         when(10), when(8), when(11), when(POD_STEP), order.status,
         order.transport_cost if 8 in done else None),
    )  # fmt: skip
    for line in order.lines:
        ctx.out.upsert(
            "scm.do_lines",
            (order.do_id, line.line_no, line.product_id, line.ordered,
             line.picked if 4 in done else None, line.shipped if 8 in done else None,
             line.received if 11 in done else None),
        )  # fmt: skip
