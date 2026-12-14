"""Trading terms (phase 12): consignment vs outright purchase and supplier back margin.

* **Consignment (konsinyasi)**: about a third of the fashion and beauty lines (own brands and
  Food & Grocery are always outright). The supplier owns the stock until it is sold; the retailer
  earns a commission. ``pos.transaction_lines.unit_cost`` of such a line is the price paid x
  (1 - commission), so COGS = sales x (1 - commission). Shrink, damage and scrap are charged
  back to the supplier (``inventory.consignment_chargebacks``), purchase order lines are marked
  and no MARKDOWN rafaksi is claimed (the supplier sets the price).
  The commission of a few lines rises by 2 points on 2026-01-01 (versioned in
  ``merch.product_terms``).
* **Back margin**: ``merch.supplier_terms`` holds the agreed rates per supplier and year,
  ``merch.supplier_income`` the invoices: a LISTING_FEE per new SKU, a DISPLAY_FEE per promotion
  of the supplier's products and a quarterly VOLUME_REBATE on the purchases at cost above a
  threshold. Rafaksi stays in ``merch.supplier_claims`` so nothing is counted twice.

Everything is a pure function of ids and days (or of the World's purchase totals).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from simulator import reference as ref
from simulator.config import START_DATE
from simulator.sales_ext import unit_hash

# ----------------------------------------------------------------------------- consignment

CONSIGNMENT_START = {  # product -> commission % until the change date
    "P004": 32, "P005": 30, "P008": 28, "P009": 28, "P011": 30, "P013": 30,
    "P016": 22, "P022": 32, "P026": 30, "P029": 30, "P034": 20, "P036": 20,
}  # fmt: skip
COMMISSION_CHANGE = date(2026, 1, 1)
COMMISSION_RISE = {"P004": 2, "P009": 2, "P011": 2, "P016": 2}  # points from the change date


def is_consignment(product_id: str) -> bool:
    return product_id in CONSIGNMENT_START


def purchase_type(product_id: str) -> str:
    return "CONSIGNMENT" if product_id in CONSIGNMENT_START else "OUTRIGHT"


def commission_pct(product_id: str, day: date) -> int | None:
    """Commission of a consignment product on ``day`` (None: outright)."""
    base = CONSIGNMENT_START.get(product_id)
    if base is None:
        return None
    return base + (COMMISSION_RISE.get(product_id, 0) if day >= COMMISSION_CHANGE else 0)


def product_term_rows(day: date) -> list[tuple]:
    """``merch.product_terms`` as known on ``day``: (product, type, commission, from, to)."""
    rows = []
    for product in ref.PRODUCTS:
        pid = product.product_id
        if not is_consignment(pid):
            rows.append((pid, "OUTRIGHT", None, START_DATE, None))
        elif pid in COMMISSION_RISE and day >= COMMISSION_CHANGE:
            first = Decimal(CONSIGNMENT_START[pid])
            second = Decimal(commission_pct(pid, day))
            end = COMMISSION_CHANGE - timedelta(days=1)
            rows.append((pid, "CONSIGNMENT", first, START_DATE, end))
            rows.append((pid, "CONSIGNMENT", second, COMMISSION_CHANGE, None))
        else:
            rows.append((pid, "CONSIGNMENT", Decimal(CONSIGNMENT_START[pid]), START_DATE, None))
    return rows


# ----------------------------------------------------------------------------- back margin

# (listing fee per SKU, display fee per promotion, quarterly rebate threshold, rebate %)
SUPPLIER_RATES = {
    "SUP01": (350, 140, 150_000, 2.0),
    "SUP02": (300, 130, 110_000, 2.0),
    "SUP03": (250, 110, 45_000, 2.5),
    "SUP04": (150, 90, 60_000, 1.5),
}
YEARLY_RISE = 0.05  # every rate rises 5 % a year
INVOICE_DAY = 5  # monthly invoices, the 5th of the next month
REBATE_INVOICE_DAY = 10  # quarterly rebate, the 10th after the quarter
SETTLE_MIN_DAYS, SETTLE_SPREAD_DAYS = 15, 40
METHODS = ("INVOICE_DEDUCTION", "CREDIT_NOTE")


def supplier_term_rows(day: date) -> list[tuple]:
    """``merch.supplier_terms``: one row per supplier and year up to the year of ``day``."""
    rows = []
    for supplier in ref.SUPPLIERS:
        listing, display, threshold, pct = SUPPLIER_RATES[supplier.supplier_id]
        for year in range(START_DATE.year, day.year + 1):
            k = (1 + YEARLY_RISE) ** (year - START_DATE.year)
            rows.append(
                (
                    supplier.supplier_id,
                    year,
                    _money(listing * k),
                    _money(display * k),
                    _money(threshold * k),
                    _money(pct),
                )
            )
    return rows


def _money(value: float) -> Decimal:
    return Decimal(str(round(value, 2))).quantize(Decimal("0.01"))


def rates(supplier_id: str, year: int) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    for row in supplier_term_rows(date(year, 1, 1)):
        if row[0] == supplier_id and row[1] == year:
            return row[2], row[3], row[4], row[5]
    raise KeyError((supplier_id, year))


@dataclass(frozen=True)
class Income:
    """One back-margin invoice; the settlement is a pure function of its id."""

    income_id: str
    supplier_id: str
    income_type: str
    period_start: date
    period_end: date
    basis_amount: Decimal
    rate: Decimal
    amount: Decimal
    invoiced_date: date

    @property
    def settle_on(self) -> date:
        days = SETTLE_MIN_DAYS + int(unit_hash("si-settle", self.income_id) * SETTLE_SPREAD_DAYS)
        return self.invoiced_date + timedelta(days=days)

    @property
    def method(self) -> str:
        return METHODS[int(unit_hash("si-method", self.income_id) * len(METHODS))]

    def row(self, day: date) -> tuple:
        """The row as it stands at the end of ``day``."""
        done = day >= self.settle_on
        return (
            self.income_id, self.supplier_id, self.income_type, self.period_start,
            self.period_end, self.basis_amount, self.rate, self.amount, self.invoiced_date,
            "SETTLED" if done else "INVOICED", self.settle_on if done else None,
            self.method if done else None,
        )  # fmt: skip


def _month_add(month: date, n: int) -> date:
    index = month.year * 12 + month.month - 1 + n
    return date(index // 12, index % 12 + 1, 1)


def _month_end(month: date) -> date:
    return _month_add(month, 1) - timedelta(days=1)


def _supplier_of(product_id: str) -> str:
    return ref.BRAND_BY_ID[ref.PRODUCT_BY_ID[product_id].brand_id].supplier_id


def lists_new(product: ref.ProductRef) -> bool:
    """Does listing this product cost a listing fee? New lines after the start, and the whole
    Food & Grocery launch."""
    return product.launch_date > START_DATE or product.category == ref.GROCERY


def new_invoices(world, day: date) -> list[Income]:
    """Invoices raised on ``day`` (empty on most days)."""
    result: list[Income] = []
    first = START_DATE.replace(day=1)  # nothing is invoiced for periods before the history
    month = _month_add(day.replace(day=1), -1)
    if day.day == INVOICE_DAY and month >= first:
        result += _listing_invoices(month, day) + _display_invoices(world, month, day)
    quarter = _month_add(day.replace(day=1), -3)
    if day.day == REBATE_INVOICE_DAY and day.month in (1, 4, 7, 10) and quarter >= first:
        result += _rebate_invoices(world, quarter, day)
    return result


def _listing_invoices(month: date, day: date) -> list[Income]:
    result = []
    for supplier in ref.SUPPLIERS:
        count = sum(
            1
            for p in ref.PRODUCTS
            if lists_new(p)
            and _supplier_of(p.product_id) == supplier.supplier_id
            and p.launch_date.replace(day=1) == month
        )
        if not count:
            continue
        fee = rates(supplier.supplier_id, month.year)[0]
        result.append(_income(supplier.supplier_id, "LISTING_FEE", month, count, fee, day))
    return result


def _display_invoices(world, month: date, day: date) -> list[Income]:
    counts: dict[str, int] = {}
    for promo in sorted(world.promos.values(), key=lambda p: p.promo_id):
        if promo.start_date.replace(day=1) != month:
            continue
        for supplier_id in sorted({_supplier_of(pid) for pid, _ in promo.items}):
            counts[supplier_id] = counts.get(supplier_id, 0) + 1
    result = []
    for supplier_id, count in sorted(counts.items()):
        fee = rates(supplier_id, month.year)[1]
        result.append(_income(supplier_id, "DISPLAY_FEE", month, count, fee, day))
    return result


def _rebate_invoices(world, quarter: date, day: date) -> list[Income]:
    result = []
    for supplier in ref.SUPPLIERS:
        sid = supplier.supplier_id
        purchases = sum(
            (world.purchases.get((sid, _month_add(quarter, i)), Decimal(0)) for i in range(3)),
            Decimal(0),
        )
        _, _, threshold, pct = rates(sid, quarter.year)
        above = purchases - threshold
        if above <= 0:
            continue
        result.append(_income(sid, "VOLUME_REBATE", quarter, above, pct / 100, day, months=3))
    return result


def _income(
    supplier_id: str,
    income_type: str,
    start: date,
    basis: Decimal | int,
    rate: Decimal,
    invoiced: date,
    months: int = 1,
) -> Income:
    basis = Decimal(basis).quantize(Decimal("0.01"))
    rate = Decimal(rate).quantize(Decimal("0.0001"))
    return Income(
        f"SI-{income_type[:3]}-{supplier_id}-{start:%Y%m}",
        supplier_id,
        income_type,
        start,
        _month_end(_month_add(start, months - 1)),
        basis,
        rate,
        (basis * rate).quantize(Decimal("0.01")),
        invoiced,
    )
