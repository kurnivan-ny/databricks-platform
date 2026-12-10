"""Step 12: month end. Store and DC expenses, sales budget.

* ``finance.store_expenses`` per store and month: RENT 25 per m2, UTILITIES 4 per m2 (x1.2 in
  winter, x1.1 in summer), MARKETING 2 % of net sales, and STAFF (kept until phase 7) = the
  month's worked hours x hourly rate plus overtime from ``hr.shifts``. The online store has
  MARKETING only. Written on the last day of a month and, for the month in progress, on the
  last day of every run (month to date; rent and utilities are full-month amounts).
* ``finance.dc_expenses``: RENT and UTILITIES per DC and month.
* ``finance.sales_budget``: last year's net sales of the month x 1.05, inserted once per store
  and month (months without last-year sales get none).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from simulator import reference as ref
from simulator import schedule
from simulator.model import DayContext
from simulator.schedule import money

RENT_PER_M2, UTILITIES_PER_M2 = 25, 4
MARKETING_SHARE = Decimal("0.02")
BUDGET_GROWTH = Decimal("1.05")


def utilities_factor(month_number: int) -> float:
    return 1.2 if month_number in (12, 1, 2) else 1.1 if month_number in (6, 7, 8) else 1.0


def run(ctx: DayContext) -> None:
    day = ctx.day
    if day == schedule.month_end(day) or ctx.is_last:
        _expenses(ctx)
    if (day.month == 1 and day.day == 1) or not ctx.world.budget_synced:
        _budget(ctx)
    ctx.world.budget_synced = True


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
