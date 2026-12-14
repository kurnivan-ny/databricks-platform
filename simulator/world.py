"""The World: simulation state that is not a pure function of the day.

It is loaded from the database at the start of every run, **as of the first day of the run**
(only rows dated before that day), so re-running a day starts from the same state as the first
time. Inside a run the steps update it day by day; nothing is carried between runs except
through the database.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from simulator import rafaksi, schedule, scm
from simulator import reference as ref
from simulator.demand import Promo
from simulator.ledger import WINDOW_DAYS, StockLedger
from simulator.schedule import month_start
from simulator.tables import TABLES

if TYPE_CHECKING:
    from simulator.db import Postgres


@dataclass
class MemberState:
    balance: int = 0  # loyalty points
    earned: dict[date, int] = field(default_factory=lambda: defaultdict(int))  # month -> points
    tier: str = "BASIC"


@dataclass
class World:
    known: dict[str, dict[tuple, tuple]] = field(default_factory=dict)  # DB state, cached tables
    listed: dict[tuple[str, str], bool] = field(default_factory=dict)  # (store, product)
    shelf: dict[str, Decimal] = field(default_factory=dict)  # product -> shelf price today
    promos: dict[str, Promo] = field(default_factory=dict)
    ledger: StockLedger = field(default_factory=StockLedger)
    crm: dict[str, MemberState] = field(default_factory=lambda: defaultdict(MemberState))
    member_txns: dict[str, list[tuple[date, str]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    # ticket_id -> (ticket_id, customer_id, store_id, channel, reason, opened_at), unresolved
    open_tickets: dict[str, tuple] = field(default_factory=dict)
    budget_synced: bool = False  # sales budget checked once for this run
    customers_synced: bool = False  # every crm.customers row compared with the database once
    net_sales: dict[tuple[str, date], Decimal] = field(
        default_factory=lambda: defaultdict(Decimal)
    )  # (store, month)
    labour: dict[tuple[str, date], Decimal] = field(
        default_factory=lambda: defaultdict(Decimal)
    )  # (store, month) staff cost
    # in-flight supply chain objects (see simulator.scm)
    dos: dict[str, scm.DeliveryOrder] = field(default_factory=dict)
    pos: dict[str, scm.PurchaseOrder] = field(default_factory=dict)
    fulfil: dict[str, scm.Fulfilment] = field(default_factory=dict)
    calendar_through: date | None = None
    # rafaksi (phase 12): discount and markdown value of the months still to be claimed, and the
    # claims in flight
    promo_discount: dict[tuple[str, str, date], Decimal] = field(
        default_factory=dict
    )  # (promo, supplier, month)
    markdown_value: dict[tuple[str, date, date], Decimal] = field(
        default_factory=dict
    )  # (product, markdown start, month)
    claims: dict[str, rafaksi.Claim] = field(default_factory=dict)
    otb_synced: bool = False  # open-to-buy plan of the month checked once for this run
    finance_synced: bool = False  # opex budget, capex and depreciation checked once

    def promo_index(self, day: date) -> list[Promo]:
        return [p for p in self.promos.values() if p.active(day)]

    # ------------------------------------------------------------------ loading

    @classmethod
    def load(cls, db: Postgres, as_of: date) -> World:
        world = cls()
        for table in TABLES:
            if table.cached:
                world.known[table.name] = {
                    tuple(row[i] for i in table.key_index): tuple(row)
                    for row in db.table_rows(table)
                }
        for (store, product), row in world.known["merch.assortment"].items():
            world.listed[(store, product)] = row[2]
        for key, row in world.known["crm.customers"].items():
            world.crm[key[0]].tier = row[7]
        world._load_promos(db)
        world._load_prices(db, as_of)
        world._load_ledger(db, as_of)
        world._load_crm(db, as_of)
        world._load_money(db, as_of)
        world._load_scm(db, as_of)
        world._load_rafaksi(db, as_of)
        world.calendar_through = db.query("SELECT max(date) FROM mdm.calendar")[0][0]
        return world

    def _load_promos(self, db: Postgres) -> None:
        for row in self.known["merch.promotions"].values():
            pid, name, mechanism, pct, start, end, funding = row
            self.promos[pid] = Promo(pid, name, mechanism, pct, start, end, funding)
        for promo_id, product_id, store_id in db.query(
            "SELECT promo_id, product_id, store_id FROM merch.promotion_items"
        ):
            self.promos[promo_id].items.add((product_id, store_id))

    def _load_prices(self, db: Postgres, as_of: date) -> None:
        for product_id, price in db.query(
            "SELECT DISTINCT ON (product_id) product_id, unit_price FROM merch.price_history"
            " WHERE valid_from < %s ORDER BY product_id, valid_from DESC",
            (as_of,),
        ):
            self.shelf[product_id] = price

    def _load_ledger(self, db: Postgres, as_of: date) -> None:
        for location, product, qty in db.query(
            "SELECT location_id, product_id, sum(quantity) FROM inventory.stock_movements"
            " WHERE business_date < %s GROUP BY 1, 2",
            (as_of,),
        ):
            self.ledger.qty[(location, product)] = int(qty)
        history: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0] * (WINDOW_DAYS - 1))
        for location, product, day, units in db.query(
            "SELECT location_id, product_id, business_date, -quantity FROM inventory.stock_movements"  # noqa: E501
            " WHERE movement_type IN ('SALE', 'DC_ISSUE') AND business_date >= %s AND business_date < %s",  # noqa: E501
            (as_of - timedelta(days=WINDOW_DAYS - 1), as_of),
        ):
            history[(location, product)][(day - as_of).days + WINDOW_DAYS - 1] += int(units)
        for key, values in history.items():
            self.ledger.set_history(key, values)

    def _load_crm(self, db: Postgres, as_of: date) -> None:
        for customer, points in db.query(
            "SELECT customer_id, sum(points) FROM crm.loyalty_ledger WHERE business_date < %s"
            " GROUP BY 1",
            (as_of,),
        ):
            self.crm[customer].balance = int(points)
        for customer, month, points in db.query(
            "SELECT customer_id, date_trunc('month', business_date)::date, sum(points)"
            " FROM crm.loyalty_ledger WHERE entry_type = 'EARN' AND business_date >= %s"
            " AND business_date < %s GROUP BY 1, 2",
            (month_start(as_of) - timedelta(days=400), as_of),
        ):
            self.crm[customer].earned[month] = int(points)
        for customer, day, txn_id in db.query(
            "SELECT customer_id, business_date, txn_id FROM pos.transactions"
            " WHERE customer_id IS NOT NULL AND txn_type = 'SALE' AND business_date >= %s"
            " AND business_date < %s ORDER BY business_date, txn_id",
            (as_of - timedelta(days=9), as_of),
        ):
            self.member_txns[customer].append((day, txn_id))
        for row in db.query(
            "SELECT ticket_id, customer_id, store_id, channel, reason, opened_at"
            " FROM crm.service_tickets WHERE resolved_at IS NULL AND opened_at < %s",
            (datetime.combine(as_of, datetime.min.time()),),
        ):
            self.open_tickets[row[0]] = tuple(row)

    def _load_money(self, db: Postgres, as_of: date) -> None:
        for store, month, amount in db.query(
            "SELECT t.store_id, date_trunc('month', t.business_date)::date,"
            " sum(CASE WHEN t.txn_type = 'SALE' THEN 1 ELSE -1 END"
            "     * (l.quantity * l.unit_price - l.discount_amount))"
            " FROM pos.transaction_lines AS l JOIN pos.transactions AS t USING (txn_id)"
            " WHERE t.store_id IS NOT NULL AND t.business_date >= %s AND t.business_date < %s"
            " GROUP BY 1, 2",
            (month_start(as_of) - timedelta(days=760), as_of),
        ):
            self.net_sales[(store, month)] = amount
        for location, month, cost in db.query(
            "SELECT s.location_id, date_trunc('month', s.work_date)::date,"
            " round(sum((extract(epoch FROM s.actual_end - s.actual_start) / 3600.0"
            "            + s.overtime_hours * 0.5) * e.hourly_rate), 2)"
            " FROM hr.shifts AS s JOIN hr.employees AS e USING (employee_id)"
            " WHERE s.status = 'WORKED' AND s.work_date >= %s AND s.work_date < %s GROUP BY 1, 2",
            (month_start(as_of), as_of),
        ):
            self.labour[(location, month)] = Decimal(cost)

    def _load_rafaksi(self, db: Postgres, as_of: date) -> None:
        """Totals of the months not claimed yet (last month and this one) and claims in flight."""
        first = month_start(month_start(as_of) - timedelta(days=1))
        for promo_id, product_id, month, discount in db.query(
            "SELECT l.promo_id, l.product_id, date_trunc('month', t.business_date)::date,"
            " sum(CASE WHEN t.txn_type = 'SALE' THEN 1 ELSE -1 END * l.discount_amount)"
            " FROM pos.transaction_lines AS l JOIN pos.transactions AS t USING (txn_id)"
            " WHERE l.promo_id IS NOT NULL AND t.store_id IS NOT NULL"
            " AND t.business_date >= %s AND t.business_date < %s GROUP BY 1, 2, 3",
            (first, as_of),
        ):
            key = (promo_id, rafaksi.PRODUCT_SUPPLIER[product_id], month)
            self.promo_discount[key] = self.promo_discount.get(key, Decimal(0)) + discount
        for day, product_id, price, units in db.query(
            "SELECT t.business_date, l.product_id, l.unit_price,"
            " sum(CASE WHEN t.txn_type = 'SALE' THEN 1 ELSE -1 END * l.quantity)"
            " FROM pos.transaction_lines AS l JOIN pos.transactions AS t USING (txn_id)"
            " WHERE t.store_id IS NOT NULL AND t.business_date >= %s AND t.business_date < %s"
            " GROUP BY 1, 2, 3",
            (first, as_of),
        ):
            product = ref.PRODUCT_BY_ID[product_id]
            start = rafaksi.markdown_start(product, day)
            gap = schedule.list_price(product, day)[0] - price
            if start and gap > 0:
                key = (product_id, start, month_start(day))
                self.markdown_value[key] = self.markdown_value.get(key, Decimal(0)) + gap * units
        for row in db.query(
            "SELECT claim_id, supplier_id, claim_type, promo_id, product_id, price_valid_from,"
            " period_start, period_end, claimed_amount, submitted_date FROM merch.supplier_claims"
            " WHERE submitted_date < %s AND submitted_date >= %s",
            (as_of, as_of - timedelta(days=120)),
        ):
            claim = rafaksi.Claim(*row)
            if claim.plan.last_event >= as_of:
                self.claims[claim.claim_id] = claim

    def _load_scm(self, db: Postgres, as_of: date) -> None:
        """Rebuild the orders in flight at the start of ``as_of``: their timelines are pure
        functions of their ids, so only the ids and lines come from the database."""
        start = datetime.combine(as_of, time())
        order_rows = db.query(
            "SELECT d.do_id, d.sto_id, s.store_id, s.dc_id, d.transporter_id, s.ordered_at"
            " FROM scm.delivery_orders AS d JOIN scm.store_orders AS s USING (sto_id)"
            " WHERE s.ordered_at < %s AND s.ordered_at >= %s",
            (start, start - timedelta(days=21)),
        )
        lines: dict[str, list[scm.DoLine]] = defaultdict(list)
        for do_id, line_no, product, ordered, picked, shipped, received in db.query(
            "SELECT do_id, line_no, product_id, ordered_qty, picked_qty, shipped_qty, received_qty"
            " FROM scm.do_lines WHERE do_id = ANY(%s) ORDER BY do_id, line_no",
            ([r[0] for r in order_rows],),
        ):
            lines[do_id].append(scm.DoLine(line_no, product, ordered, picked, shipped, received))
        for do_id, sto_id, store, dc, transporter, ordered_at in order_rows:
            order = scm.DeliveryOrder(
                do_id, sto_id, store, dc, transporter, ordered_at, lines[do_id]
            )
            scm.plan_delivery(order)
            if order.plan[scm.POD_STEP] < start:
                continue
            order.applied = {s for s, ts in order.plan.items() if ts < start}
            for line in order.lines:  # forget what the run being repeated has not done yet
                line.picked = line.picked if 4 in order.applied else None
                line.shipped = line.shipped if 8 in order.applied else None
                line.received = line.received if 11 in order.applied else None
                if 11 not in order.applied:
                    self.ledger.on_order[(store, line.product_id)] = (
                        self.ledger.on_order.get((store, line.product_id), 0) + line.ordered
                    )
            if 8 in order.applied:
                order.transport_cost = scm.transport_cost(
                    order, sum(x.shipped or 0 for x in order.lines)
                )
            self.dos[do_id] = order

        po_rows = db.query(
            "SELECT po_id, supplier_id, dc_id, ordered_at FROM scm.purchase_orders"
            " WHERE ordered_at < %s AND ordered_at >= %s",
            (start, start - timedelta(days=45)),
        )
        po_lines: dict[str, list[scm.PoLine]] = defaultdict(list)
        for po_id, line_no, product, qty in db.query(
            "SELECT po_id, line_no, product_id, po_qty FROM scm.po_lines WHERE po_id = ANY(%s)"
            " ORDER BY po_id, line_no",
            ([r[0] for r in po_rows],),
        ):
            po_lines[po_id].append(scm.PoLine(line_no, product, qty))
        for po_id, supplier, dc, ordered_at in po_rows:
            po = scm.PurchaseOrder(po_id, supplier, dc, ordered_at, po_lines[po_id])
            scm.plan_purchase(po)
            if po.plan[8] < start:
                continue
            po.applied = {s for s, ts in po.plan.items() if ts < start}
            for line in po.lines:
                self.ledger.on_order[(dc, line.product_id)] = (
                    self.ledger.on_order.get((dc, line.product_id), 0) + line.ordered
                )
            self.pos[po_id] = po

        for order_id, source, placed, kind in db.query(
            "SELECT f.order_id, f.fulfilled_from, t.txn_ts, t.fulfillment_type"
            " FROM scm.fulfillment_orders AS f JOIN pos.transactions AS t ON t.txn_id = f.order_id"
            " WHERE t.business_date < %s AND t.business_date >= %s",
            (as_of, as_of - timedelta(days=7)),
        ):
            order = scm.Fulfilment(order_id, placed, kind, source)
            if order.delivered_at >= start:
                self.fulfil[order_id] = order
