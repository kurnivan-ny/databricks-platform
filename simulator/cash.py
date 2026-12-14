"""Cash over/short (``pos.cash_counts``): one row per store, cashier and day.

Receipts carry no cashier, so each CASH receipt and cash refund of a store is attributed to one
of the cashiers on duty by a stable hash of its id. expected_cash = opening float + cash sales -
cash refunds; the rows of a store and day add up exactly to the CASH payments of
``pos.transactions``. Most counts are exact or within a few cents; the cashiers who also void
far more than the rest (``sales_ext.outlier_factor``) show recurring shortages. Online has no
cash counts. Written once the day is over.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from simulator import reference as ref
from simulator import sales_ext, schedule
from simulator.config import CLOSE_HOUR
from simulator.model import Txn
from simulator.rng import make_rng
from simulator.sales_ext import unit_hash

FLOAT = Decimal("100.00")
OUTLIER_FACTOR = 6.0  # same threshold as the void outliers
OUTLIER_SHORT_RATE = 0.55  # share of days an outlier cashier is short
SUPERVISORS = ("Supervisor", "Store Manager")


def cashiers(store_id: str, day: date) -> list:
    staff = sales_ext.till_staff(store_id, day)
    chosen = [e for e in staff if e.role == "Cashier"] or staff
    return sorted(chosen, key=lambda e: e.employee_id)


def _cents(value: float) -> Decimal:
    return Decimal(str(round(value, 2))).quantize(Decimal("0.01"))


def difference(store_id: str, day: date, employee, expected: Decimal) -> Decimal:
    rng = make_rng("cash-count", store_id, day.isoformat(), employee.employee_id)
    outlier = sales_ext.outlier_factor(employee.employee_id) >= OUTLIER_FACTOR
    if outlier and rng.random() < OUTLIER_SHORT_RATE:
        return max(-_cents(rng.uniform(3, 30)), -expected)
    draw = rng.random()
    if draw < 0.80:
        return Decimal("0.00")
    size = rng.uniform(0.05, 0.50) if draw < 0.95 else rng.uniform(0.5, 5.0)
    sign = -1 if rng.random() < 0.6 else 1
    return max(sign * _cents(size), -expected)


def cash_count_rows(day: date, txns: list[Txn], method_of: Callable[[Txn], str]) -> list[tuple]:
    """Rows of ``pos.cash_counts`` for the day: (store, date, cashier, supervisor, opening_float,
    cash_sales, cash_refunds, expected, counted, difference, counted_at)."""
    sales: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    refunds: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    staff_of: dict[str, list] = {}
    for store in ref.STORES:
        if schedule.store_trading(store, day):
            staff_of[store.store_id] = cashiers(store.store_id, day)
    for txn in txns:
        if txn.channel != "STORE" or txn.store_id not in staff_of or txn.invalid or not txn.lines:
            continue
        staff = staff_of[txn.store_id]
        if not staff or method_of(txn) != "CASH":
            continue
        cashier = staff[int(unit_hash("cashier", txn.txn_id) * len(staff))]
        key = (txn.store_id, cashier.employee_id)
        if txn.txn_type == "SALE":
            sales[key] += txn.net
        else:
            refunds[key] += -txn.net
    rows = []
    for store_id, staff in sorted(staff_of.items()):
        leads = [e for e in sales_ext.till_staff(store_id, day) if e.role in SUPERVISORS]
        leads.sort(key=lambda e: e.employee_id)
        for employee in staff:
            key = (store_id, employee.employee_id)
            cash_in, cash_out = sales[key], refunds[key]
            expected = FLOAT + cash_in - cash_out
            counted = max(Decimal("0.00"), expected + difference(store_id, day, employee, expected))
            diff = counted - expected
            lead = None
            if leads:
                lead = leads[
                    int(unit_hash("lead", store_id, day, employee.employee_id) * len(leads))
                ]
            minutes = int(unit_hash("count-time", store_id, day, employee.employee_id) * 40)
            counted_at = datetime.combine(day, time(CLOSE_HOUR)) + timedelta(minutes=minutes)
            rows.append(
                (
                    store_id, day, employee.employee_id, lead.employee_id if lead else None,
                    FLOAT, cash_in, cash_out, expected, counted, diff, counted_at,
                )
            )  # fmt: skip
    return rows
