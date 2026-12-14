"""Step 1: calendar and master data in ``mdm``; ``pos.stores`` / ``pos.products`` follow.

Everything is derived from the schedules (``simulator.schedule``): a store appears 14 days
before it opens, a product 7 days before its launch, list prices change on their plan, and
discontinued products are soft-deleted (and relaunched). Only rows that differ from the
database are written.

Phase 12: brands carry ``is_own_brand``, products ``shelf_life_days`` (NULL = does not expire),
and the yearly MARKDOWN support terms per supplier (``merch.rafaksi_terms``) are published.
"""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta

from simulator import fiscal, holidays, rafaksi, schedule, terms
from simulator import reference as ref
from simulator.config import CALENDAR_AHEAD_DAYS
from simulator.model import DayContext
from simulator.schedule import money


def run(ctx: DayContext) -> None:
    out, day = ctx.out, ctx.day
    for s in ref.SUPPLIERS:
        out.upsert(
            "mdm.suppliers",
            (
                s.supplier_id,
                s.name,
                s.lead_time_days,
                money(s.reliability).quantize(money("0.001")),
            ),
        )
    for b in ref.BRANDS:
        out.upsert("mdm.brands", (b.brand_id, b.name, b.supplier_id, b.is_own_brand))
    for term in rafaksi.term_rows(day):
        out.upsert("merch.rafaksi_terms", term)
    for d in ref.DCS:
        out.upsert(
            "mdm.distribution_centers",
            (d.dc_id, d.name, d.city, list(d.regions), d.capacity_units_day),
        )
    for t in ref.TRANSPORTERS:
        out.upsert("mdm.transporters", (t.transporter_id, t.name, list(t.cities)))

    for store in ref.ALL_STORES:
        if not schedule.store_visible(store, day):
            continue
        virtual = store.is_online
        out.upsert(
            "mdm.stores",
            (
                store.store_id,
                store.name,
                store.region,
                store.city,
                store.selling_area_m2,
                store.open_date,
                virtual,
                store.dc_id,
                False,
            ),
        )
        out.upsert(
            "pos.stores",
            (
                store.store_id,
                store.name,
                store.region,
                store.city,
                store.selling_area_m2,
                store.open_date,
                virtual,
                False,
                None,
            ),
        )

    for product in ref.PRODUCTS:
        if not schedule.product_visible(product, day):
            continue
        price, cost = schedule.list_price(product, day)
        deleted = schedule.product_deleted(product, day)
        deleted_at = None
        if deleted:
            start = ref.DISCONTINUED[product.product_id][0]
            deleted_at = datetime.combine(start, time(), tzinfo=UTC)
        out.upsert(
            "mdm.products",
            (
                product.product_id,
                product.name,
                product.category,
                product.subcategory,
                product.brand_id,
                price,
                cost,
                product.case_size,
                deleted,
                deleted_at,
                product.shelf_life_days,
            ),
        )
        out.upsert(
            "pos.products",
            (product.product_id, product.name, product.category, price, cost, deleted, deleted_at),
        )

    visible = {p.product_id for p in ref.PRODUCTS if schedule.product_visible(p, day)}
    for row in terms.product_term_rows(day):
        if row[0] in visible:
            out.upsert("merch.product_terms", row)
    for row in terms.supplier_term_rows(day):
        out.upsert("merch.supplier_terms", row)

    if not ctx.world.calendars_synced:  # fixed tables: compared with the database once per run
        for holiday_row in holidays.ROWS:
            out.upsert("mdm.holidays", tuple(holiday_row))
        for fiscal_row in fiscal.rows():
            out.upsert("mdm.fiscal_calendar", fiscal_row)
        ctx.world.calendars_synced = True

    # Calendar rows are published ahead of time (so the lakehouse has next months' dates).
    first = day if ctx.world.calendar_through is None else ctx.world.calendar_through + timedelta(1)
    last = day + timedelta(days=CALENDAR_AHEAD_DAYS)
    d = first
    while d <= last:
        out.upsert("mdm.calendar", schedule.calendar_row(d))
        d += timedelta(days=1)
    ctx.world.calendar_through = max(last, ctx.world.calendar_through or last)
