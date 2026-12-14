"""Step 10: DC inbound. Weekly purchase orders per supplier, receiving steps, DC_RECEIPT.

Each DC reviews once a week (DC01 Tuesday, DC02 Thursday). For every product of a supplier the
position (on hand + on order) is compared with the reorder point: demand rate x (supplier lead
time + 7 review + 7 safety days); below it the DC orders up to lead time + 7 + 28 days of
demand, rounded up to ``case_size``. A PO is one supplier and one DC. The supplier's
``reliability`` decides whether it is late (2-9 days) and delivers short (82-98 % of some
lines); the goods receipt (stage 8, ``DC_RECEIPT``, ``source_ref = po_id``) books what was
checked. ``scm.inbound_events`` carries stages 1-8 (quantities at 2, 5 and 7).
"""

from __future__ import annotations

import math
from datetime import datetime, time, timedelta

from simulator import reference as ref
from simulator import schedule, terms
from simulator.demand import expected_dc_daily_units
from simulator.model import DayContext
from simulator.scm import PO_STEPS, PoLine, PurchaseOrder, plan_purchase
from simulator.steps.s07_replenish import round_up

REVIEW_WEEKDAY = {"DC01": 1, "DC02": 3}
REVIEW_DAYS, SAFETY_DAYS, ORDER_COVER_DAYS = 7, 10, 28
EXPECTED_SHARE = 0.9


def run(ctx: DayContext) -> None:
    _create(ctx)
    world = ctx.world
    for po_id in sorted(world.pos):
        po = world.pos[po_id]
        _advance(ctx, po)
        _write(ctx, po)
        if 8 in po.applied:
            del world.pos[po_id]


def _create(ctx: DayContext) -> None:
    day, ledger = ctx.day, ctx.world.ledger
    for dc in ref.DCS:
        if day.weekday() != REVIEW_WEEKDAY[dc.dc_id]:
            continue
        for supplier in ref.SUPPLIERS:
            lines = []
            for product in ref.PRODUCTS:
                brand = ref.BRAND_BY_ID[product.brand_id]
                if brand.supplier_id != supplier.supplier_id or not schedule.product_visible(
                    product, day
                ):
                    continue
                pid = product.product_id
                rate = max(
                    ledger.avg_daily_sales(dc.dc_id, pid),
                    EXPECTED_SHARE
                    * expected_dc_daily_units(dc.dc_id, pid, max(day, product.launch_date)),
                )
                position = ledger.on_hand(dc.dc_id, pid) + ledger.on_order.get((dc.dc_id, pid), 0)
                lead = supplier.lead_time_days
                if rate > 0 and position < rate * (lead + REVIEW_DAYS + SAFETY_DAYS):
                    need = math.ceil(rate * (lead + REVIEW_DAYS + ORDER_COVER_DAYS) - position)
                    lines.append((pid, round_up(max(need, 1), product.case_size)))
            if not lines:
                continue
            rng = ctx.rng(10, dc.dc_id, supplier.supplier_id)
            ordered_at = datetime.combine(day, time(9)) + timedelta(minutes=rng.randrange(0, 90))
            po = PurchaseOrder(
                f"PO{day:%y%m%d}-{dc.dc_id}-{supplier.supplier_id}", supplier.supplier_id, dc.dc_id,
                ordered_at, [PoLine(i, pid, qty) for i, (pid, qty) in enumerate(lines, start=1)],
            )  # fmt: skip
            plan_purchase(po)
            ctx.world.pos[po.po_id] = po
            for line in po.lines:
                ledger.add_on_order(dc.dc_id, line.product_id, line.ordered)


def _advance(ctx: DayContext, po: PurchaseOrder) -> None:
    cutoff, ledger = ctx.cutoff, ctx.world.ledger
    for step in PO_STEPS:
        if step in po.applied:
            continue
        ts = po.plan[step]
        if ts > cutoff:
            break
        po.applied.add(step)
        qty = {
            2: sum(x.ordered for x in po.lines),
            5: sum(x.arrived for x in po.lines),
            7: sum(x.checked or 0 for x in po.lines),
        }.get(step)
        ctx.out.insert(
            "scm.inbound_events",
            (f"{po.po_id}-{step:02d}", po.po_id, step, ts.replace(microsecond=0), qty),
        )
        if step == 8:
            for line in po.lines:
                if line.received:
                    ledger.receive(po.dc_id, line.product_id, line.received, "DC_RECEIPT", po.po_id)
                    ctx.world.add_purchase(
                        po.supplier_id, line.product_id, ts.date(), line.received
                    )  # purchases at cost feed the volume rebate
                    brand = ref.PRODUCT_BY_ID[line.product_id].brand_id
                    key = (po.dc_id, "INBOUND", brand)
                    ctx.data.dc_units[key] = ctx.data.dc_units.get(key, 0) + line.received
                ledger.add_on_order(po.dc_id, line.product_id, -line.ordered)


def _write(ctx: DayContext, po: PurchaseOrder) -> None:
    done, plan = po.applied, po.plan
    if not ctx.visible(po.ordered_at):
        return
    released = plan[2].replace(microsecond=0) if 2 in done else None
    ctx.out.upsert(
        "scm.purchase_orders",
        (po.po_id, po.supplier_id, po.dc_id, po.ordered_at.replace(microsecond=0), released,
         po.expected_at.replace(microsecond=0) if 2 in done else None, po.status),
    )  # fmt: skip
    for line in po.lines:
        ctx.out.upsert(
            "scm.po_lines",
            (po.po_id, line.line_no, line.product_id, line.ordered,
             line.checked if 7 in done else None, line.received if 8 in done else None,
             plan[8].replace(microsecond=0) if 8 in done else None,
             terms.purchase_type(line.product_id)),
        )  # fmt: skip
