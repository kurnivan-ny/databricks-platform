"""Rafaksi: what suppliers compensate for price adjustments, and the claims that collect it.

Two entitlements exist:

* **PROMO**   the supplier share of a promotion's discount (``merch.promotions.funding_pct``).
* **MARKDOWN** the supplier share of a markdown (clearance price below list), from the
  yearly ``merch.rafaksi_terms``.

Once a month each supplier submits its claims for the month before (5th to 7th, one supplier
a day): one claim per promotion, and one per markdown (product and the ``valid_from`` of its
MARKDOWN price). The entitlement is what really sold: discount or markdown value of the month
(returns subtracted) times the share. Suppliers claim 85-100 % of it (under-claiming is
leakage), about 8 % of claims are rejected, the rest is approved at 90-100 % of the claim and
settled 15-60 days later, now and then only in part. The row moves SUBMITTED -> APPROVED /
REJECTED -> SETTLED on those days; every date and amount is a pure function of the claim id and
the claimed amount, so a claim in flight is rebuilt from the database like an order.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from simulator import reference as ref
from simulator import schedule, terms
from simulator.config import START_DATE
from simulator.rng import make_rng
from simulator.schedule import money

# MARKDOWN support share per supplier in the first year; +5 points every following year.
MARKDOWN_SUPPORT = {"SUP01": 50, "SUP02": 40, "SUP03": 30, "SUP04": 35}
CLAIM_SHARE = (0.85, 1.0)  # of the entitlement
APPROVED_SHARE = (0.90, 1.0)  # of the claimed amount
REJECT_RATE = 0.08
PARTIAL_SETTLE_RATE = 0.15
PARTIAL_SHARE = (0.5, 0.95)
REVIEW_DAYS = (7, 25)  # submission -> decision
SETTLE_DAYS = (15, 60)  # decision -> settlement
SUBMIT_FIRST_DAY = 5  # day of the month the first supplier submits
MIN_CLAIM = Decimal("5.00")
REJECT_REASONS = ("NOT_IN_AGREEMENT", "LATE_SUBMISSION", "DUPLICATE_CLAIM", "MISSING_PROOF")
PRODUCT_SUPPLIER = {p.product_id: ref.BRAND_BY_ID[p.brand_id].supplier_id for p in ref.PRODUCTS}


# ----------------------------------------------------------------------------- terms


def support_pct(supplier_id: str, year: int) -> Decimal:
    return Decimal(MARKDOWN_SUPPORT[supplier_id] + 5 * (year - START_DATE.year))


def term_rows(day: date) -> list[tuple]:
    """``merch.rafaksi_terms``: one MARKDOWN term per supplier and year, published on 1 January
    (and for the first year on the first day)."""
    rows = []
    for supplier in ref.SUPPLIERS:
        for year in range(START_DATE.year, day.year + 1):
            rows.append(
                (
                    supplier.supplier_id,
                    "MARKDOWN",
                    support_pct(supplier.supplier_id, year),
                    date(year, 1, 1),
                    date(year, 12, 31),
                )
            )
    return rows


# ----------------------------------------------------------------------------- accumulators


def markdown_start(product: ref.ProductRef, day: date) -> date | None:
    """First day of the clearance ``day`` belongs to (None outside a clearance)."""
    if terms.is_consignment(product.product_id) or not schedule.markdown_pct(product, day):
        return None  # consignment: the supplier sets the price, no markdown support
    return date(day.year, 1, 6) if product.season == "W" else date(day.year, 8, 10)


def book_line(
    world,
    product_id: str,
    day: date,
    promo_id: str | None,
    discount: Decimal,
    unit_price: Decimal,
    quantity: int,
    sign: int,
) -> None:
    """Add one receipt line (``sign`` +1 sale, -1 return) to the month's discount and markdown
    totals the claims are made from."""
    month = schedule.month_start(day)
    if promo_id and discount:
        key = (promo_id, PRODUCT_SUPPLIER[product_id], month)
        world.promo_discount[key] = world.promo_discount.get(key, Decimal(0)) + sign * discount
    product = ref.PRODUCT_BY_ID[product_id]
    start = markdown_start(product, day)
    if start:
        gap = schedule.list_price(product, day)[0] - unit_price
        if gap > 0:
            key = (product_id, start, month)
            world.markdown_value[key] = (
                world.markdown_value.get(key, Decimal(0)) + sign * gap * quantity
            )


def forget_before(world, month: date) -> None:
    """Drop totals of months that can no longer be claimed."""
    for totals in (world.promo_discount, world.markdown_value):
        for key in [k for k in totals if k[2] < month]:
            del totals[key]


# ----------------------------------------------------------------------------- claims


@dataclass(frozen=True)
class Plan:
    decided_on: date
    rejected: bool
    reject_reason: str | None
    approved_amount: Decimal
    settle_on: date | None
    settled_amount: Decimal | None
    method: str | None

    @property
    def last_event(self) -> date:
        return self.settle_on or self.decided_on


@dataclass(frozen=True)
class Claim:
    claim_id: str
    supplier_id: str
    claim_type: str  # PROMO | MARKDOWN
    promo_id: str | None
    product_id: str | None
    price_valid_from: date | None
    period_start: date
    period_end: date
    claimed_amount: Decimal
    submitted_date: date

    @property
    def plan(self) -> Plan:
        return plan_claim(self.claim_id, self.claimed_amount, self.submitted_date)

    def row(self, day: date) -> tuple:
        """The row as it stands on ``day`` (the claim moves with the dates of its plan)."""
        plan = self.plan
        status, approved, approved_on = "SUBMITTED", None, None
        settled = settled_on = method = reason = None
        if day >= plan.decided_on:
            status = "REJECTED" if plan.rejected else "APPROVED"
            approved, approved_on, reason = (
                plan.approved_amount,
                plan.decided_on,
                plan.reject_reason,
            )
        if plan.settle_on is not None and day >= plan.settle_on:
            status, settled, settled_on, method = (
                "SETTLED",
                plan.settled_amount,
                plan.settle_on,
                plan.method,
            )
        return (
            self.claim_id, self.supplier_id, self.claim_type, self.promo_id, self.product_id,
            self.price_valid_from, self.period_start, self.period_end, self.claimed_amount,
            self.submitted_date, status, approved, approved_on, settled, settled_on, method,
            reason,
        )  # fmt: skip

    def event_days(self) -> tuple[date, ...]:
        plan = self.plan
        return tuple(d for d in (self.submitted_date, plan.decided_on, plan.settle_on) if d)


def plan_claim(claim_id: str, claimed: Decimal, submitted: date) -> Plan:
    rng = make_rng("claim", claim_id)
    decided = submitted + timedelta(days=rng.randint(*REVIEW_DAYS))
    if rng.random() < REJECT_RATE:
        return Plan(decided, True, rng.choice(REJECT_REASONS), Decimal("0.00"), None, None, None)
    approved = money(claimed * Decimal(str(round(rng.uniform(*APPROVED_SHARE), 4))))
    settle_on = decided + timedelta(days=rng.randint(*SETTLE_DAYS))
    settled = approved
    if rng.random() < PARTIAL_SETTLE_RATE:
        settled = money(approved * Decimal(str(round(rng.uniform(*PARTIAL_SHARE), 4))))
    method = "INVOICE_DEDUCTION" if rng.random() < 0.65 else "CREDIT_NOTE"
    return Plan(decided, False, None, approved, settle_on, settled, method)


def submitting_supplier(day: date) -> ref.SupplierRef | None:
    """The supplier that submits its claims on ``day``."""
    index = day.day - SUBMIT_FIRST_DAY
    return ref.SUPPLIERS[index] if 0 <= index < len(ref.SUPPLIERS) else None


def new_claims(world, day: date) -> list[Claim]:
    """Claims the supplier submitting today makes for last month, from the month's totals."""
    supplier = submitting_supplier(day)
    if supplier is None:
        return []
    month = schedule.month_start(schedule.month_start(day) - timedelta(days=1))
    month_end = schedule.month_end(month)
    claims = []

    def claim(claim_id: str, kind: str, entitlement: Decimal, **reference) -> None:
        share = Decimal(str(round(make_rng("claim-share", claim_id).uniform(*CLAIM_SHARE), 4)))
        claimed = money(entitlement * share)
        if claimed >= MIN_CLAIM:
            claims.append(
                Claim(
                    claim_id,
                    supplier.supplier_id,
                    kind,
                    reference.get("promo_id"),
                    reference.get("product_id"),
                    reference.get("price_valid_from"),
                    month,
                    month_end,
                    claimed,
                    day,
                )
            )

    for (promo_id, supplier_id, m), discount in sorted(world.promo_discount.items()):
        funding = world.promos[promo_id].funding_pct
        if m == month and supplier_id == supplier.supplier_id and funding > 0:
            claim(
                f"CL-{month:%Y%m}-{supplier_id}-{promo_id}",
                "PROMO",
                discount * funding / 100,
                promo_id=promo_id,
            )
    pct = support_pct(supplier.supplier_id, month.year)
    for (product_id, start, m), value in sorted(world.markdown_value.items()):
        if m == month and PRODUCT_SUPPLIER[product_id] == supplier.supplier_id:
            claim(
                f"CL-{month:%Y%m}-{product_id}-{start:%y%m%d}",
                "MARKDOWN",
                value * pct / 100,
                product_id=product_id,
                price_valid_from=start,
            )
    return claims
