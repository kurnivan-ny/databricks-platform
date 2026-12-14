"""Step 11: staff. ``hr.employees``, ``hr.trainings``, shifts and attendance (stores and DCs),
DC productivity (``scm.manpower_shifts``) and the DC targets / SLA reference tables.

Shifts are written for completed days only. A full-time employee works 5 days a week (8 h), a
part-timer 3 days (5 h), early or late block; a few are late, sick or absent, and some work
overtime. A store's staff cost (worked hours x hourly rate, overtime x 1.5) is added to
``world.labour`` for the month-end STAFF expense of step 12. DC worked hours and cost are split
into INBOUND (receivers, half of forklift and supervisors) and OUTBOUND, then shared over the
brands in proportion to the units moved that day (steps 8 and 10, plus online orders shipped from
the DC); a day without units spreads the hours evenly with zero output.

Phase 12: monthly store audits and rare safety incidents (``simulator.ops``) are written when a
day is over; the monthly DC capacity is published with the other monthly reference rows.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from decimal import Decimal

from simulator import ops, people, schedule
from simulator import reference as ref
from simulator.demand import expected_dc_daily_units
from simulator.model import DayContext
from simulator.schedule import money

COURSES = (
    "Customer Service",
    "Safety and Fire",
    "Cash Handling",
    "Product Knowledge",
    "Loss Prevention",
)
SICK_RATE, ABSENT_RATE = 0.025, 0.015
LATE_RATE, OVERTIME_RATE = 0.15, 0.12
COURSE_CHANCE = 1 / 500  # per employee and day
FULL_HOURS, PART_HOURS = 8, 5
STORE_START = (9, 13, 16)  # early, late (full time), late (part time)
DC_START = (6, 14, 15)
INBOUND_ROLES = {"Receiver"}
OUTBOUND_ROLES = {"Picker", "Packer"}
OUTPUT_PER_HOUR = {"INBOUND": 30.0, "OUTBOUND": 22.0}
# (process, step) -> target hours since the previous step
SLA = {
    "INBOUND": (0, 4, 12, 48, 24, 1, 4, 2),
    "OUTBOUND": (0, 1, 14, 3, 0.5, 2, 0.5, 0.5, 1, 4, 3),
    "FULFILMENT": (0, 6, 4, 14),
}


def run(ctx: DayContext) -> None:
    staff = people.employees()
    for e in staff:
        if e.hired_at > ctx.day:
            break  # employees are sorted by hire date
        left = e.left_at if e.left_at and e.left_at <= ctx.day else None
        ctx.out.upsert(
            "hr.employees",
            (
                e.employee_id,
                e.full_name,
                e.email,
                e.phone,
                e.location_id,
                e.role,
                e.contract,
                e.hourly_rate,
                e.hired_at,
                left,
            ),
        )
    if ctx.complete:
        _trainings(ctx, staff)
        _shifts(ctx, staff)
        run_dc_labour(ctx)
        _audits_and_incidents(ctx)
    _reference(ctx)


def _audits_and_incidents(ctx: DayContext) -> None:
    day = ctx.day
    for store in ref.STORES:
        for row in ops.audit_due(store, day):
            ctx.out.insert("hr.store_audits", row)
    for location in [s.store_id for s in ref.STORES if schedule.store_open(s, day)] + [
        d.dc_id for d in ref.DCS
    ]:
        row = ops.incident(ctx.rng(11, "incident", location), location, day)
        if row:
            ctx.out.insert("hr.safety_incidents", row)


def _trainings(ctx: DayContext, staff) -> None:
    rng = ctx.rng(11, "training")
    day = ctx.day
    for e in staff:
        if e.hired_at > day:
            break
        if not e.employed(day):
            continue
        if e.hired_at >= schedule.START_DATE and day == e.hired_at + timedelta(days=10):
            ctx.out.insert(
                "hr.trainings", (f"TR-{e.employee_id}-ONB", e.employee_id, "Onboarding", day)
            )
        elif rng.random() < COURSE_CHANCE:
            ctx.out.insert(
                "hr.trainings",
                (f"TR-{e.employee_id}-{day:%y%m%d}", e.employee_id, rng.choice(COURSES), day),
            )


def _area(employee: people.Employee) -> str:
    if employee.role in INBOUND_ROLES:
        return "INBOUND"
    if employee.role in OUTBOUND_ROLES:
        return "OUTBOUND"
    return "INBOUND" if int(employee.employee_id[1:]) % 2 else "OUTBOUND"


def _shifts(ctx: DayContext, staff) -> None:
    day, world = ctx.day, ctx.world
    month = schedule.month_start(day)
    by_location: dict[str, list[people.Employee]] = {}
    for e in staff:
        if e.hired_at > day:
            break
        if e.employed(day):
            by_location.setdefault(e.location_id, []).append(e)
    for location, employees in sorted(by_location.items()):
        is_dc = location in ref.DC_BY_ID
        if not is_dc and not schedule.store_trading(ref.STORE_BY_ID[location], day):
            continue
        starts = DC_START if is_dc else STORE_START
        rng = ctx.rng(11, "shifts", location)
        for e in employees:
            u, late, over, late_min, over_h = (
                rng.random(),
                rng.random(),
                rng.random(),
                rng.randrange(1, 13),
                rng.choice((0.5, 1.0, 1.5, 2.0)),
            )
            if day.weekday() in e.days_off:
                continue
            hours = FULL_HOURS if e.contract == "FULL" else PART_HOURS
            start_hour = starts[0] if e.block == 0 else starts[1 if e.contract == "FULL" else 2]
            planned_start = datetime.combine(day, time(start_hour))
            planned_end = planned_start + timedelta(hours=hours)
            status = (
                "SICK" if u < SICK_RATE else "ABSENT" if u < SICK_RATE + ABSENT_RATE else "WORKED"
            )
            actual_start = actual_end = None
            overtime = Decimal("0.00")
            if status == "WORKED":
                actual_start = planned_start + timedelta(
                    minutes=late_min if late < LATE_RATE else 0
                )
                if over < OVERTIME_RATE:
                    overtime = Decimal(str(over_h)).quantize(Decimal("0.01"))
                actual_end = planned_end + timedelta(hours=float(overtime))
                worked = (actual_end - actual_start).total_seconds() / 3600
                cost = (worked + 0.5 * float(overtime)) * float(e.hourly_rate)
                if is_dc:
                    area = _area(e)
                    ctx.data.dc_hours[(location, area)] = (
                        ctx.data.dc_hours.get((location, area), 0.0) + worked
                    )
                    ctx.data.dc_cost[(location, area)] = (
                        ctx.data.dc_cost.get((location, area), 0.0) + cost
                    )
                else:
                    world.labour[(location, month)] += Decimal(str(round(cost, 4)))
            ctx.out.upsert(
                "hr.shifts",
                (
                    f"{e.employee_id}-{day:%Y%m%d}",
                    e.employee_id,
                    location,
                    day,
                    planned_start,
                    planned_end,
                    actual_start,
                    actual_end,
                    status,
                    overtime,
                ),
            )


def run_dc_labour(ctx: DayContext) -> None:
    """``scm.manpower_shifts``: DC hours and cost per area and brand for the day."""
    units = dict(ctx.data.dc_units)
    for txn in ctx.data.online_orders:  # online orders shipped from a DC are outbound work
        if txn.stock_location in ref.DC_BY_ID:
            for line in txn.lines:
                brand = ref.PRODUCT_BY_ID[line.product_id].brand_id
                key = (txn.stock_location, "OUTBOUND", brand)
                units[key] = units.get(key, 0) + line.quantity
    brands = [b.brand_id for b in ref.BRANDS]
    for (dc, area), hours in sorted(ctx.data.dc_hours.items()):
        cost = ctx.data.dc_cost.get((dc, area), 0.0)
        moved = {b: units.get((dc, area, b), 0) for b in brands}
        total = sum(moved.values())
        for brand in brands:
            share = moved[brand] / total if total else 1 / len(brands)
            if share <= 0:
                continue
            ctx.out.insert(
                "scm.manpower_shifts",
                (
                    dc,
                    ctx.day,
                    area,
                    brand,
                    Decimal(str(round(hours * share, 2))),
                    moved[brand],
                    money(cost * share),
                ),
            )


def _reference(ctx: DayContext) -> None:
    """SLA targets and monthly DC targets (published on the first day of a run and of a month)."""
    day = ctx.day
    if day.day != 1 and day != schedule.START_DATE and not ctx.is_last:
        return
    for process, hours in SLA.items():
        for step, target in enumerate(hours, start=1):
            ctx.out.upsert("scm.sla", (process, step, Decimal(str(target)), schedule.START_DATE))
    month = schedule.month_start(day)
    days = (schedule.next_month(month) - month).days
    for dc in ref.DCS:
        ctx.out.insert("scm.dc_capacity", ops.dc_capacity_row(dc, month))
        for brand in ref.BRANDS:
            target = round(
                sum(
                    expected_dc_daily_units(dc.dc_id, p.product_id, max(day, p.launch_date))
                    for p in ref.PRODUCTS
                    if p.brand_id == brand.brand_id
                )
                * days
            )
            per_hour = OUTPUT_PER_HOUR["OUTBOUND"]
            ctx.out.upsert(
                "scm.targets",
                (
                    dc.dc_id,
                    brand.brand_id,
                    month,
                    target,
                    Decimal(str(per_hour)),
                    money(target / per_hour * 14.5 * 1.15),
                    dc.capacity_units_day * 26,
                ),
            )
