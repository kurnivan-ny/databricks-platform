"""Supply chain objects: delivery orders (DC to store), purchase orders (supplier to DC) and
online fulfilment, each with a deterministic timeline.

The timeline of an order is a pure function of its id (``make_rng``), so an order that is in
flight when a run ends is rebuilt from the database on the next run (``World.load``) and
continues exactly as if the run had never stopped. Steps 8 and 10 *apply* the stages whose
time has come: they write the event, move stock in the ledger, and update the order rows.

Delivery order (outbound, steps as in ``scm.outbound_events``):
  1 STO created  2 DO released  3 pick start  4 pick done  5 pack start  6 pack done
  7 loaded  8 goods issue (DC_ISSUE)  9 departure  10 arrival  11 store goods receipt (RECEIPT)
  12 proof of delivery back (no event row, ``pod_back_at``)
Purchase order (inbound, ``scm.inbound_events``):
  1 created  2 released to supplier (qty)  3 confirmed  4 shipped  5 arrived (qty)
  6 unloading  7 quality check (qty)  8 goods receipt (DC_RECEIPT)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from simulator import holidays, o2o
from simulator import reference as ref
from simulator.rng import make_rng
from simulator.schedule import money

# ----------------------------------------------------------------------------- delivery orders

TRANSIT_HOURS = {  # (DC city, store city): base hours on the road
    ("Northport", "Northport"): 3,
    ("Northport", "Eastfield"): 7,
    ("Southbay", "Southbay"): 3,
    ("Southbay", "Westlake"): 8,
}
DELAY_CHANCE = {"T01": 0.12, "T02": 0.18, "T03": 0.10}  # per transporter
TRANSPORT_BASE = Decimal("95.00")
TRANSPORT_PER_HOUR = Decimal("22.00")
TRANSPORT_PER_UNIT = Decimal("0.18")
DO_STEPS = range(1, 13)
POD_STEP = 12


@dataclass
class DoLine:
    line_no: int
    product_id: str
    ordered: int
    picked: int | None = None
    shipped: int | None = None
    received: int | None = None


@dataclass
class DeliveryOrder:
    do_id: str
    sto_id: str
    store_id: str
    dc_id: str
    transporter_id: str
    ordered_at: datetime
    lines: list[DoLine]
    plan: dict[int, datetime] = field(default_factory=dict)
    eta: datetime | None = None
    applied: set[int] = field(default_factory=set)
    transport_cost: Decimal | None = None

    @property
    def status(self) -> str:
        for step, name in (
            (12, "COMPLETED"),
            (11, "PENDING_POD"),
            (10, "PENDING_GR"),
            (9, "IN_TRANSIT"),
            (8, "GI"),
        ):
            if step in self.applied:
                return name
        return "OPEN"


def pick_transporter(store: ref.StoreRef, key: str) -> str:
    candidates = [t.transporter_id for t in ref.TRANSPORTERS if store.city in t.cities]
    return make_rng("transporter", key).choice(candidates)


def plan_delivery(order: DeliveryOrder) -> None:
    """Fill ``order.plan`` (stage times) and ``order.eta``; pure function of the order id."""
    rng = make_rng("do", order.do_id)
    store = ref.STORE_BY_ID[order.store_id]
    dc = ref.DC_BY_ID[order.dc_id]
    t = order.ordered_at
    plan = {1: t, 2: t + timedelta(minutes=rng.randrange(15, 60))}
    day_after = datetime.combine(t.date() + timedelta(days=1), time(6)) + timedelta(
        minutes=rng.randrange(0, 90)
    )
    plan[3] = day_after
    plan[4] = plan[3] + timedelta(hours=rng.uniform(1.5, 4.0))
    plan[5] = plan[4] + timedelta(minutes=rng.randrange(10, 40))
    plan[6] = plan[5] + timedelta(hours=rng.uniform(1.0, 2.5))
    plan[7] = plan[6] + timedelta(minutes=rng.randrange(15, 45))
    plan[8] = plan[7] + timedelta(minutes=rng.randrange(10, 45))
    plan[9] = plan[8] + timedelta(minutes=rng.randrange(20, 90))
    base = TRANSIT_HOURS[(dc.city, store.city)] * (1.3 if order.transporter_id == "T03" else 1.0)
    delay = rng.uniform(3, 30) if rng.random() < DELAY_CHANCE[order.transporter_id] else 0.0
    order.eta = plan[9] + timedelta(hours=base)
    plan[10] = plan[9] + timedelta(hours=base + delay)
    receipt = plan[10] + timedelta(hours=rng.uniform(0.5, 4.0))
    if receipt.hour >= 21 or receipt.hour < 8:  # the store is closed: receive next morning
        nxt = receipt.date() + (timedelta(days=1) if receipt.hour >= 21 else timedelta())
        receipt = datetime.combine(nxt, time(9)) + timedelta(minutes=rng.randrange(0, 90))
    plan[11] = receipt
    plan[12] = receipt + timedelta(hours=rng.uniform(20, 72))
    order.plan = plan


def transport_cost(order: DeliveryOrder, units: int) -> Decimal:
    hours = (order.plan[10] - order.plan[9]).total_seconds() / 3600
    surcharge = Decimal("1.15") if order.transporter_id == "T03" else Decimal(1)
    return money(
        (
            TRANSPORT_BASE
            + TRANSPORT_PER_HOUR * Decimal(str(round(hours, 2)))
            + TRANSPORT_PER_UNIT * units
        )
        * surcharge
    )


# ----------------------------------------------------------------------------- purchase orders

PO_STEPS = range(1, 9)


@dataclass
class PoLine:
    line_no: int
    product_id: str
    ordered: int
    arrived: int = 0  # planned outcome, known to the plan only
    checked: int | None = None
    received: int | None = None


@dataclass
class PurchaseOrder:
    po_id: str
    supplier_id: str
    dc_id: str
    ordered_at: datetime
    lines: list[PoLine]
    plan: dict[int, datetime] = field(default_factory=dict)
    expected_at: datetime | None = None
    applied: set[int] = field(default_factory=set)

    @property
    def status(self) -> str:
        names = {8: "COMPLETED", 7: "RECEIVING", 6: "RECEIVING", 5: "ARRIVED", 4: "IN_TRANSIT",
                 3: "CONFIRMED", 2: "RELEASED", 1: "CREATED"}  # fmt: skip
        for step in range(8, 0, -1):
            if step in self.applied:
                return names[step]
        return "CREATED"


def plan_purchase(order: PurchaseOrder) -> None:
    """Stage times and line outcomes (arrived / checked / received) from the PO id: the
    supplier's lead time and reliability drive delay and short delivery."""
    rng = make_rng("po", order.po_id)
    supplier = next(s for s in ref.SUPPLIERS if s.supplier_id == order.supplier_id)
    t1 = order.ordered_at
    t2 = t1 + timedelta(hours=rng.uniform(2, 8))
    t3 = t2 + timedelta(hours=rng.uniform(4, 24))
    late_days = 0 if rng.random() < supplier.reliability else rng.randint(2, 9)
    # promised for the end of the day the lead time runs out
    order.expected_at = datetime.combine(
        (t2 + timedelta(days=supplier.lead_time_days)).date() + timedelta(days=1), time()
    )
    arrive_day = (t2 + timedelta(days=supplier.lead_time_days + late_days)).date()
    t5 = datetime.combine(arrive_day, time(8)) + timedelta(minutes=rng.randrange(0, 8 * 60))
    t4 = max(t3 + timedelta(hours=2), t5 - timedelta(days=rng.randint(2, 4)))
    t6 = t5 + timedelta(minutes=rng.randrange(20, 120))
    t7 = t6 + timedelta(hours=rng.uniform(2, 6))
    t8 = t7 + timedelta(hours=rng.uniform(0.5, 3))
    order.plan = {1: t1, 2: t2, 3: t3, 4: t4, 5: t5, 6: t6, 7: t7, 8: t8}
    short = late_days > 0 or rng.random() > supplier.reliability
    for line in order.lines:
        fill = rng.uniform(0.82, 0.98) if short and rng.random() < 0.6 else 1.0
        line.arrived = max(0, round(line.ordered * fill))
        rejected = 1 if rng.random() < 0.02 and line.arrived > 1 else 0
        line.checked = line.arrived - rejected  # outcome; hidden until step 7 is applied
        line.received = line.checked


# ----------------------------------------------------------------------------- online fulfilment

PROMISE_HOURS = 24


@dataclass
class Fulfilment:
    order_id: str
    placed_at: datetime
    kind: str  # DELIVERY | CLICK_COLLECT
    source: str  # DC id or store id
    promised_at: datetime = field(init=False)
    picked_at: datetime = field(init=False)
    shipped_at: datetime | None = field(init=False)
    delivered_at: datetime = field(init=False)

    def __post_init__(self) -> None:
        rng = make_rng("fulfil", self.order_id)
        self.promised_at = self.placed_at + timedelta(hours=PROMISE_HOURS)
        from_dc = self.source in ref.DC_BY_ID
        ready = self.placed_at  # an order placed on a closed holiday is picked when work resumes
        while holidays.closed(ready.date()):
            ready = datetime.combine(ready.date() + timedelta(days=1), time(9))
        if self.kind == "CLICK_COLLECT":
            slow = rng.random() < 0.06
            self.picked_at = ready + timedelta(
                hours=rng.uniform(4, 20) if slow else rng.uniform(0.3, 3)
            )
            self.shipped_at = None
            self.delivered_at = self.picked_at + timedelta(hours=rng.uniform(1, 20))  # collected
            if o2o.not_collected(self.order_id):  # the deadline passes: the order is cancelled
                self.delivered_at = self.picked_at + timedelta(days=o2o.PICKUP_DAYS)
            return
        slow = rng.random() < (0.10 if from_dc else 0.06)
        pick = rng.uniform(14, 30) if slow else rng.uniform(1, 6 if from_dc else 4)
        self.picked_at = ready + timedelta(hours=pick)
        self.shipped_at = self.picked_at + timedelta(
            hours=rng.uniform(1.5, 3.5 if from_dc else 2.5)
        )
        transit = rng.uniform(3, 10) if from_dc else rng.uniform(1, 5)
        self.delivered_at = self.shipped_at + timedelta(
            hours=transit + (rng.uniform(8, 30) if rng.random() < 0.05 else 0)
        )

    def status(self, cutoff: datetime) -> str:
        collect = self.kind == "CLICK_COLLECT"
        if cutoff >= self.delivered_at:
            if collect and o2o.not_collected(self.order_id):
                return "NOT_COLLECTED"
            return "COLLECTED" if collect else "DELIVERED"
        if self.shipped_at is not None and cutoff >= self.shipped_at:
            return "SHIPPED"
        if cutoff >= self.picked_at:
            return "READY" if collect else "PICKED"
        return "PLACED"

    def row(self, cutoff: datetime) -> tuple:
        def seen(ts: datetime | None) -> datetime | None:
            return ts.replace(microsecond=0) if ts is not None and ts <= cutoff else None

        return (
            self.order_id, self.source, self.promised_at.replace(microsecond=0),
            seen(self.picked_at), seen(self.shipped_at), seen(self.delivered_at),
            self.status(cutoff),
        )  # fmt: skip

    def finished(self, day: date) -> bool:
        return self.delivered_at.date() < day
