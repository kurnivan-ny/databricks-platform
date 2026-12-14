"""Step 12: month end. Store and DC expenses, sales budget.

* ``finance.store_expenses`` per store and month: RENT 25 per m2, UTILITIES 4 per m2 (x1.2 in
  winter, x1.1 in summer), MARKETING 2 % of net sales, and STAFF (kept until phase 7) = the
  month's worked hours x hourly rate plus overtime from ``hr.shifts``. The online store has
  MARKETING only. Written on the last day of a month and, for the month in progress, on the
  last day of every run (month to date; rent and utilities are full-month amounts).
* ``finance.dc_expenses``: RENT and UTILITIES per DC and month.
* ``finance.sales_budget``: last year's net sales of the month x 1.05, inserted once per store
  and month (months without last-year sales get none).
* Phase 12: ``finance.opex_budget`` (a year at a time), ``finance.store_capex`` (on the capex
  date) and ``finance.depreciation`` (the month's charge on its first day) from
  ``simulator.capex``; and the monthly supplier rafaksi claims with their progress
  (``merch.supplier_claims``, ``simulator.rafaksi``), written when a day is over; and the
  supplier back-margin invoices (``merch.supplier_income``, ``simulator.terms``).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from simulator import capex, rafaksi, schedule, terms
from simulator import reference as ref
from simulator.capex import utilities_factor
from simulator.model import DayContext
from simulator.schedule import money

RENT_PER_M2, UTILITIES_PER_M2 = 25, 4
MARKETING_SHARE = Decimal("0.02")
BUDGET_GROWTH = Decimal("1.05")


def run(ctx: DayContext) -> None:
    day = ctx.day
    if day == schedule.month_end(day) or ctx.is_last:
        _expenses(ctx)
    if (day.month == 1 and day.day == 1) or not ctx.world.budget_synced:
        _budget(ctx)
    ctx.world.budget_synced = True
    _capex(ctx)
    if ctx.complete:
        _claims(ctx)
        _income(ctx)


def _capex(ctx: DayContext) -> None:
    day, out = ctx.day, ctx.out
    for item in capex.capex_due(day):
        out.insert("finance.store_capex", item.row())
    if day.day == 1 or not ctx.world.finance_synced:
        for row in capex.depreciation_rows(schedule.month_start(day)):
            out.insert("finance.depreciation", row)
    # a year at a time; a store that appears in master data later gets its budget that day
    if (day.month == 1 and day.day == 1) or not ctx.world.finance_synced:
        stores = [s for s in ref.ALL_STORES if schedule.store_visible(s, day)]
    else:
        stores = [
            s for s in ref.ALL_STORES
            if s.open_date - timedelta(days=schedule.STORE_LEAD_DAYS) == day
        ]  # fmt: skip
    for row in capex.opex_budget_rows(day.year, stores):
        out.insert("finance.opex_budget", row)
    ctx.world.finance_synced = True


def _claims(ctx: DayContext) -> None:
    """Submit last month's claims (5th-7th), then move every claim in flight along its plan."""
    world, day = ctx.world, ctx.day
    for claim in rafaksi.new_claims(world, day):
        world.claims[claim.claim_id] = claim
    for claim_id in sorted(world.claims):
        claim = world.claims[claim_id]
        if day in claim.event_days():
            ctx.out.upsert("merch.supplier_claims", claim.row(day))
        if day >= claim.plan.last_event:
            del world.claims[claim_id]
    if day.day == 1:
        rafaksi.forget_before(world, schedule.month_start(day - timedelta(days=1)))


def _income(ctx: DayContext) -> None:
    """Back-margin invoices (``merch.supplier_income``): raised on their invoice day, settled
    15-55 days later."""
    world, day = ctx.world, ctx.day
    for item in terms.new_invoices(world, day):
        world.income[item.income_id] = item
    for income_id in sorted(world.income):
        item = world.income[income_id]
        if day in (item.invoiced_date, item.settle_on):
            ctx.out.upsert("merch.supplier_income", item.row(day))
        if day >= item.settle_on:
            del world.income[income_id]


def _expenses(ctx: DayContext) -> None:
    world, out, day = ctx.world, ctx.out, ctx.day
    month = schedule.month_start(day)
    for store in ref.ALL_STORES:
        if store.open_date > schedule.month_end(day):
            continue
        sid = store.store_id
        marketing = money(
            MARKETING_SHARE * max(world.net_sales.get((sid, month), Decimal(0)), Decimal(0))
        )
        rows = [("MARKETING", marketing)]
        if store.selling_area_m2:
            area = store.selling_area_m2
            rows += [
                ("RENT", money(area * RENT_PER_M2)),
                ("UTILITIES", money(area * UTILITIES_PER_M2 * utilities_factor(day.month))),
                ("STAFF", money(world.labour.get((sid, month), Decimal(0)))),
            ]
        for category, amount in rows:
            out.upsert("finance.store_expenses", (sid, month, category, amount))
    for dc in ref.DCS:
        out.upsert("finance.dc_expenses", (dc.dc_id, month, "RENT", money(dc.rent_month)))
        out.upsert(
            "finance.dc_expenses",
            (dc.dc_id, month, "UTILITIES", money(dc.utilities_month * utilities_factor(day.month))),
        )


def _budget(ctx: DayContext) -> None:
    world, out, year = ctx.world, ctx.out, ctx.day.year
    known = out.known.get("finance.sales_budget", {})
    for store in ref.ALL_STORES:
        for m in range(1, 13):
            month, last_year = date(year, m, 1), date(year - 1, m, 1)
            sales = world.net_sales.get((store.store_id, last_year), Decimal(0))
            if sales > 0 and (store.store_id, month) not in known:
                out.upsert(
                    "finance.sales_budget", (store.store_id, month, money(sales * BUDGET_GROWTH))
                )
