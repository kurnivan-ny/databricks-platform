"""Operations sources: store audits, safety incidents and DC capacity.

* ``audit_date``/``audit_rows``: every store is audited monthly on each audit type (a 40-item
  checklist); the failed items fall slowly over time and differ by store.
* ``incident``: rare accidents per location and day, severity decides the lost time.
* ``dc_capacity``: capacity per DC and month (peak months have extra temporary capacity, a DC
  adds pallet positions after an expansion).
"""

from __future__ import annotations

import random
from datetime import date
from decimal import Decimal
from functools import cache

from simulator import people, schedule
from simulator import reference as ref
from simulator.config import START_DATE
from simulator.rng import make_rng

# ----------------------------------------------------------------------------- audits

AUDIT_TYPES = ("STORE_STANDARDS", "SAFETY_COMPLIANCE", "CLEANLINESS")
CHECKLIST_ITEMS = 40
TYPE_EXTRA_FAILS = {"STORE_STANDARDS": 0.0, "SAFETY_COMPLIANCE": -0.8, "CLEANLINESS": 0.6}


def audit_date(store_id: str, month: date, audit_type: str) -> date:
    """Day of the month (5th to 26th) the store is audited."""
    return month.replace(day=make_rng("audit-day", store_id, month, audit_type).randint(5, 26))


@cache
def _store_fails(store_id: str) -> float:
    return make_rng("audit-store", store_id).uniform(2.5, 7.0)


def audit_row(store_id: str, month: date, audit_type: str) -> tuple:
    rng = make_rng("audit", store_id, month, audit_type)
    months = (month.year - START_DATE.year) * 12 + month.month - START_DATE.month
    mean = max(0.5, _store_fails(store_id) + TYPE_EXTRA_FAILS[audit_type] - 0.08 * months)
    failed = max(0, min(CHECKLIST_ITEMS, round(rng.gauss(mean, 1.8))))
    score = round(100 * (CHECKLIST_ITEMS - failed) / CHECKLIST_ITEMS)
    return (
        store_id, month, audit_type, audit_date(store_id, month, audit_type), CHECKLIST_ITEMS,
        failed, score,
    )  # fmt: skip


# ----------------------------------------------------------------------------- incidents

STORE_INCIDENT_RATE = 0.0015  # per store and day
DC_INCIDENT_RATE = 0.008  # per DC and day
STORE_TYPES = (("SLIP_TRIP_FALL", 0.40), ("LIFTING_INJURY", 0.20), ("CUT", 0.15),
               ("FIRE_ALARM", 0.10), ("OTHER", 0.15))  # fmt: skip
DC_TYPES = (("SLIP_TRIP_FALL", 0.25), ("LIFTING_INJURY", 0.30), ("CUT", 0.10),
            ("FORKLIFT_INCIDENT", 0.25), ("OTHER", 0.10))  # fmt: skip
SEVERITIES = (("NEAR_MISS", 0.40), ("MINOR", 0.40), ("MODERATE", 0.17), ("SEVERE", 0.03))
LOST_HOURS = {"NEAR_MISS": (0, 0), "MINOR": (0, 8), "MODERATE": (8, 80), "SEVERE": (80, 400)}


def incident(rng: random.Random, location: str, day: date) -> tuple | None:
    """One incident row (or None) for a location and day; ``rng`` is the location's stream."""
    is_dc = location in ref.DC_BY_ID
    if rng.random() >= (DC_INCIDENT_RATE if is_dc else STORE_INCIDENT_RATE):
        return None
    types = DC_TYPES if is_dc else STORE_TYPES
    kind = rng.choices([t for t, _ in types], weights=[w for _, w in types])[0]
    severity = rng.choices([s for s, _ in SEVERITIES], weights=[w for _, w in SEVERITIES])[0]
    low, high = LOST_HOURS[severity]
    hours = Decimal(str(round(rng.uniform(low, high) * 2) / 2)) if high else Decimal("0.0")
    staff = [e for e in people.employees() if e.location_id == location and e.employed(day)]
    employee = rng.choice(staff).employee_id if staff else None
    return (
        f"INC-{location}-{day:%Y%m%d}", "DC" if is_dc else "STORE", location, day, kind,
        severity, employee, hours,
    )  # fmt: skip


# ----------------------------------------------------------------------------- DC capacity

PALLETS = {"DC01": 4800, "DC02": 4000}
EXPANSION = {"DC02": (date(2026, 3, 1), 1.10)}  # DC id: (from month, factor on pallet positions)
PEAK_MONTHS = (11, 12)
PEAK_EXTRA = 0.15  # temporary capacity in the peak season


def dc_capacity_row(dc: ref.DcRef, month: date) -> tuple:
    units = dc.capacity_units_day * (1 + PEAK_EXTRA if month.month in PEAK_MONTHS else 1)
    pallets = PALLETS[dc.dc_id]
    if dc.dc_id in EXPANSION and month >= EXPANSION[dc.dc_id][0]:
        pallets *= EXPANSION[dc.dc_id][1]
    return (dc.dc_id, month, round(units), round(pallets))


def audit_due(store: ref.StoreRef, day: date) -> list[tuple]:
    """Audits carried out on ``day`` (stores that are open)."""
    if not schedule.store_open(store, day):
        return []
    month = schedule.month_start(day)
    return [
        audit_row(store.store_id, month, kind)
        for kind in AUDIT_TYPES
        if audit_date(store.store_id, month, kind) == day
    ]
