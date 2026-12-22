"""Phase 12 sources against a real PostgreSQL (never Neon): migrate, seed 109 days, check.

Runs only when PG_TEST_URL points at a throw-away Postgres superuser connection (see
test_simulator_postgres.py). Each test starts from an empty database.
"""

import os
from datetime import date, datetime

import pytest

URL = os.environ.get("PG_TEST_URL")
pytestmark = pytest.mark.skipif(not URL, reason="PG_TEST_URL not set (needs a test Postgres)")

SCHEMAS = ("pos", "mdm", "merch", "crm", "inventory", "scm", "hr", "finance")
START = date(2025, 1, 1)
END = datetime(2025, 4, 20)  # 109 days: the first supplier claims have been decided
NEW_TABLES = (
    "inventory.expiry_checks", "merch.rafaksi_terms", "merch.supplier_claims",
    "merch.competitor_prices", "merch.otb_plan", "pos.voids", "pos.web_sessions_day",
    "pos.online_order_cancellations", "crm.nps_responses", "scm.dc_capacity",
    "scm.truck_trips", "scm.truck_trip_stops", "hr.store_audits", "hr.safety_incidents",
    "finance.opex_budget", "finance.store_capex", "finance.depreciation",
    "merch.product_terms", "merch.supplier_terms", "merch.supplier_income",
    "inventory.consignment_chargebacks", "pos.cash_counts", "pos.gift_cards",
    "pos.gift_card_ledger", "mdm.holidays", "mdm.fiscal_calendar", "crm.vouchers",
    "crm.voucher_redemptions",
)  # fmt: skip


@pytest.fixture
def seeded():
    from simulator import engine
    from simulator.db import Postgres

    pg = Postgres.connect(URL)
    for schema in SCHEMAS:
        pg.conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    pg.conn.execute("DROP TABLE IF EXISTS public.schema_migrations")
    pg.conn.execute(
        "DO $$ BEGIN CREATE ROLE lakehouse_ro NOLOGIN;"
        " EXCEPTION WHEN duplicate_object THEN NULL; END $$"
    )
    engine.seed(pg, START, END)
    yield pg
    pg.close()


def scalar(db, sql, *params):
    return db.conn.execute(sql, params).fetchone()[0]


def counts(db):
    from simulator.tables import TABLES

    return {t.name: scalar(db, f"SELECT count(*) FROM {t.name}") for t in TABLES}


def test_a_short_seed_fills_every_phase12_table(seeded):
    rows = counts(seeded)
    for table in NEW_TABLES:
        if table != "hr.safety_incidents":  # rare: a few months may have none
            assert rows[table] > 0, table
        assert scalar(seeded, "SELECT has_table_privilege('lakehouse_ro', %s, 'SELECT')", table)
    assert (
        scalar(
            seeded, "SELECT count(*) FROM inventory.stock_movements WHERE movement_type = 'SCRAP'"
        )
        > 0
    )
    assert scalar(seeded, "SELECT count(*) FROM mdm.products WHERE shelf_life_days IS NOT NULL") > 0
    assert scalar(seeded, "SELECT count(*) FROM mdm.brands WHERE is_own_brand") > 0
    assert scalar(seeded, "SELECT count(*) FROM pos.transactions WHERE payment_method IS NULL") == 0


def test_scrap_keeps_stock_consistent(seeded):
    assert scalar(seeded, "SELECT count(*) FROM inventory.stock_on_hand WHERE quantity < 0") == 0
    assert scalar(seeded, "SELECT sum(quantity) FROM inventory.stock_on_hand") == scalar(
        seeded, "SELECT sum(quantity) FROM inventory.stock_movements"
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM inventory.stock_movements m"
            " JOIN mdm.products p USING (product_id)"
            " WHERE m.movement_type = 'SCRAP' AND (p.shelf_life_days IS NULL OR m.quantity >= 0)",
        )
        == 0
    )
    share = scalar(
        seeded,
        "SELECT -sum(CASE WHEN movement_type = 'SCRAP' THEN quantity END)::float"
        " / -sum(CASE WHEN movement_type = 'SALE' THEN quantity END)"
        " FROM inventory.stock_movements m JOIN mdm.products p USING (product_id)"
        " WHERE p.shelf_life_days IS NOT NULL",
    )
    assert 0.001 < share < 0.02
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM inventory.expiry_checks WHERE units_expiring_30d <"
            " units_expiring_7d OR earliest_expiry_date < check_date",
        )
        == 0
    )


def test_rafaksi_claim_amounts_follow_the_status_path(seeded):
    assert scalar(seeded, "SELECT count(DISTINCT status) FROM merch.supplier_claims") >= 2
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM merch.supplier_claims WHERE approved_amount > claimed_amount"
            " OR settled_amount > approved_amount"
            " OR (status = 'SUBMITTED' AND (approved_amount IS NOT NULL"
            "     OR settled_amount IS NOT NULL))"
            " OR (status = 'SETTLED' AND settled_amount IS NULL)"
            " OR (status = 'REJECTED' AND (reject_reason IS NULL OR settled_amount IS NOT NULL))"
            " OR (status <> 'REJECTED' AND reject_reason IS NOT NULL)",
        )
        == 0
    )
    # claimed = 85-100 % of what the promotion really discounted x its supplier funding
    ratios = seeded.query(
        "SELECT c.claimed_amount / (sum(l.discount_amount * CASE WHEN t.txn_type = 'SALE'"
        " THEN 1 ELSE -1 END) * pr.funding_pct / 100)"
        " FROM merch.supplier_claims c JOIN merch.promotions pr USING (promo_id)"
        " JOIN pos.transaction_lines l ON l.promo_id = c.promo_id"
        " JOIN pos.transactions t USING (txn_id)"
        " JOIN mdm.products p ON p.product_id = l.product_id"
        " JOIN mdm.brands b ON b.brand_id = p.brand_id AND b.supplier_id = c.supplier_id"
        " WHERE t.store_id IS NOT NULL AND t.business_date BETWEEN c.period_start AND c.period_end"
        " GROUP BY c.claim_id, c.claimed_amount, pr.funding_pct"
    )
    assert ratios and all(0.84 <= float(r[0]) <= 1.001 for r in ratios)
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM merch.supplier_claims c WHERE claim_type = 'MARKDOWN'"
            " AND NOT EXISTS (SELECT 1 FROM merch.price_history h"
            " WHERE h.product_id = c.product_id AND h.valid_from = c.price_valid_from"
            " AND h.reason = 'MARKDOWN')",
        )
        == 0
    )


def test_cancelled_online_orders_are_not_sold_or_fulfilled(seeded):
    cancelled = scalar(seeded, "SELECT count(*) FROM pos.online_order_cancellations")
    placed = scalar(
        seeded,
        "SELECT count(*) FROM pos.transactions WHERE channel = 'ONLINE' AND txn_type = 'SALE'",
    )
    assert 0.02 <= cancelled / (cancelled + placed) <= 0.045
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM pos.online_order_cancellations c WHERE EXISTS"
            " (SELECT 1 FROM pos.transactions t WHERE t.txn_id = c.order_id)"
            " OR EXISTS (SELECT 1 FROM scm.fulfillment_orders f WHERE f.order_id = c.order_id)",
        )
        == 0
    )
    # web funnel: orders of the day = completed receipts + cancelled orders
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM (SELECT business_date, sum(orders) o, sum(cancelled_orders) c"
            " FROM pos.web_sessions_day GROUP BY 1) w WHERE w.o - w.c <> (SELECT count(*)"
            " FROM pos.transactions t WHERE t.channel = 'ONLINE' AND t.txn_type = 'SALE'"
            " AND t.business_date = w.business_date"
            " AND COALESCE(t.order_origin, '') <> 'ENDLESS_AISLE')"
            " OR w.c <> (SELECT count(*) FROM pos.online_order_cancellations x"
            " WHERE x.business_date = w.business_date)",
        )
        == 0
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM (SELECT business_date, source, sum(sessions) s,"
            " sum(add_to_cart) c FROM pos.web_sessions_day GROUP BY 1, 2) w"
            " JOIN pos.web_traffic t USING (business_date)"
            " WHERE t.source = w.source AND (t.sessions <> w.s OR t.add_to_cart <> w.c)",
        )
        == 0
    )


def test_payment_voids_trucks_and_budget_are_consistent(seeded):
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM pos.transactions WHERE channel = 'ONLINE'"
            " AND payment_method = 'CASH'",
        )
        == 0
    )
    assert scalar(seeded, "SELECT count(DISTINCT payment_method) FROM pos.transactions") == 6
    assert scalar(seeded, "SELECT count(DISTINCT void_type) FROM pos.voids") == 4
    # a trip carries exactly what its delivery orders shipped
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM scm.truck_trips t WHERE t.loaded_units <> (SELECT"
            " sum(units_loaded) FROM scm.truck_trip_stops s WHERE s.trip_id = t.trip_id)",
        )
        == 0
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM (SELECT s.do_id FROM scm.truck_trip_stops s JOIN scm.do_lines d"
            " USING (do_id) GROUP BY s.do_id, s.units_loaded"
            " HAVING sum(d.shipped_qty) <> s.units_loaded) x",
        )
        == 0
    )
    # the budget has the expense categories of every booked expense
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM finance.store_expenses e WHERE NOT EXISTS (SELECT 1"
            " FROM finance.opex_budget b WHERE b.store_id = e.store_id"
            " AND b.budget_month = e.expense_month AND b.category = e.category)",
        )
        == 0
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM finance.depreciation d JOIN finance.store_capex c"
            " USING (capex_id) WHERE d.amount > c.amount OR d.net_book_value >= c.amount",
        )
        == 0
    )


def test_phase12_check_constraints_reject_bad_rows(seeded):
    import psycopg

    def rejected(sql: str) -> bool:
        try:
            with seeded.conn.transaction():
                seeded.conn.execute(sql)
        except psycopg.errors.CheckViolation:
            return True
        return False

    movement = (
        "INSERT INTO inventory.stock_movements (location_id, product_id, movement_type, quantity,"
        " business_date, source_ref) VALUES ('S001', 'P001', '{}', -1, '2025-01-01', 'check')"
    )
    assert rejected(movement.format("EXPIRED"))
    assert not rejected(movement.format("SCRAP"))
    assert rejected(
        "UPDATE pos.transactions SET payment_method = 'CASH' WHERE txn_id ="
        " (SELECT min(txn_id) FROM pos.transactions WHERE channel = 'ONLINE')"
    )
    assert rejected(
        "UPDATE pos.transactions SET payment_method = 'BARTER' WHERE txn_id ="
        " (SELECT min(txn_id) FROM pos.transactions)"
    )
    assert rejected(
        "UPDATE merch.supplier_claims SET settled_amount = approved_amount + 1"
        " WHERE status = 'SETTLED'"
    )
    assert rejected("UPDATE merch.supplier_claims SET status = 'PAID' WHERE status = 'SETTLED'")
    assert rejected("UPDATE pos.online_order_cancellations SET reason = 'BORED'")
    assert rejected("UPDATE merch.competitor_prices SET competitor = 'Competitor D'")
    assert rejected("UPDATE scm.truck_trips SET fill_rate = 1.2")
    assert rejected("UPDATE hr.store_audits SET score = 101")


def test_phase12_rerun_changes_nothing(seeded):
    from simulator import engine

    before = counts(seeded)
    claims = "SELECT claim_id, status, settled_amount FROM merch.supplier_claims ORDER BY 1"
    state = seeded.query(claims)
    engine.seed(seeded, START, END)  # resumes at the last day
    engine.tick(seeded, END)
    assert counts(seeded) == before
    assert seeded.query(claims) == state


def test_claims_in_flight_continue_the_same_after_a_resume(seeded):
    from simulator import engine

    claims = "SELECT claim_id, status, approved_amount, settled_amount FROM merch.supplier_claims"
    continuous = (seeded.query(claims + " ORDER BY 1"), counts(seeded))
    for schema in SCHEMAS:
        seeded.conn.execute(f"DROP SCHEMA {schema} CASCADE")
    seeded.conn.execute("DROP TABLE public.schema_migrations")
    # stop while the first claims are submitted and not yet decided, then carry on
    engine.seed(seeded, START, datetime(2025, 2, 9))
    engine.seed(seeded, START, END)
    assert (seeded.query(claims + " ORDER BY 1"), counts(seeded)) == continuous


def test_o2o_flows_are_consistent_in_the_database(seeded):
    assert scalar(seeded, "SELECT count(*) FROM pos.transactions WHERE return_channel = 'BORIS'")
    online_returns = scalar(
        seeded,
        "SELECT count(*) FROM pos.transactions WHERE txn_type = 'RETURN' AND channel = 'ONLINE'"
        " AND return_channel IN ('BORIS', 'COURIER')",
    )
    boris = scalar(seeded, "SELECT count(*) FROM pos.transactions WHERE return_channel = 'BORIS'")
    assert 0.2 <= boris / online_returns <= 0.5
    # a BORIS return is at a physical store and goes back to that store's stock
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM pos.transactions WHERE return_channel = 'BORIS'"
            " AND store_id = 'S900'",
        )
        == 0
    )
    # endless aisle: saved_units = the units of the orders; they are fulfilled like DC orders
    assert scalar(
        seeded, "SELECT count(*) FROM pos.transactions WHERE order_origin = 'ENDLESS_AISLE'"
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM (SELECT t.ordering_store_id s, l.product_id p, t.business_date"
            " d, sum(l.quantity) u FROM pos.transactions t JOIN pos.transaction_lines l"
            " USING (txn_id) WHERE t.order_origin = 'ENDLESS_AISLE' GROUP BY 1, 2, 3) e"
            " FULL JOIN (SELECT store_id s, product_id p, business_date d, saved_units u"
            " FROM inventory.lost_sales WHERE saved_units > 0) x USING (s, p, d)"
            " WHERE e.u IS DISTINCT FROM x.u",
        )
        == 0
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM pos.transactions t WHERE t.order_origin = 'ENDLESS_AISLE'"
            " AND NOT EXISTS (SELECT 1 FROM scm.fulfillment_orders f WHERE f.order_id = t.txn_id)",
        )
        == 0
    )
    # an uncollected click and collect order is reversed in full and the stock restored
    assert scalar(
        seeded, "SELECT count(*) FROM pos.transactions WHERE return_channel = 'NOT_COLLECTED'"
    )
    value = "SELECT sum(quantity * unit_price - discount_amount) FROM pos.transaction_lines"
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM pos.transactions r WHERE r.return_channel = 'NOT_COLLECTED'"
            f" AND ({value} WHERE txn_id = r.txn_id) IS DISTINCT FROM"
            f" ({value} WHERE txn_id = r.original_txn_id)",
        )
        == 0
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM pos.transactions r WHERE r.return_channel = 'NOT_COLLECTED'"
            " AND NOT EXISTS (SELECT 1 FROM scm.fulfillment_orders f WHERE f.order_id ="
            " r.original_txn_id AND f.status = 'NOT_COLLECTED')",
        )
        == 0
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM inventory.stock_movements WHERE movement_type = 'SALE'"
            " AND quantity > 0",
        )
        == 0
    )


def test_consignment_and_back_margin_are_consistent_in_the_database(seeded):
    assert scalar(seeded, "SELECT count(*) FROM merch.product_terms") >= 40
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM pos.transaction_lines l JOIN pos.transactions t USING (txn_id)"
            " JOIN merch.product_terms p ON p.product_id = l.product_id AND t.business_date"
            " BETWEEN p.valid_from AND COALESCE(p.valid_to, DATE '9999-12-31')"
            " WHERE p.purchase_type = 'CONSIGNMENT' AND abs(l.quantity * l.unit_cost -"
            " (l.quantity * l.unit_price - l.discount_amount) * (1 - p.commission_pct / 100))"
            " > 0.01 * l.quantity",
        )
        == 0
    )
    assert scalar(
        seeded,
        "SELECT count(*) FROM pos.transaction_lines l JOIN merch.product_terms p"
        " USING (product_id) WHERE p.purchase_type = 'CONSIGNMENT'",
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM merch.supplier_claims c JOIN merch.product_terms p"
            " USING (product_id) WHERE c.claim_type = 'MARKDOWN'"
            " AND p.purchase_type = 'CONSIGNMENT'",
        )
        == 0
    )
    assert scalar(seeded, "SELECT count(*) FROM inventory.consignment_chargebacks")
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM scm.po_lines l JOIN merch.product_terms p USING (product_id)"
            " WHERE l.purchase_type <> p.purchase_type AND p.valid_to IS NULL",
        )
        == 0
    )
    assert scalar(seeded, "SELECT count(DISTINCT income_type) FROM merch.supplier_income") >= 2
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM merch.supplier_income"
            " WHERE amount <> round(basis_amount * rate, 2)",
        )
        == 0
    )


def test_cash_counts_and_gift_cards_are_consistent_in_the_database(seeded):
    sales = (
        "SELECT t.store_id, t.business_date, sum(CASE WHEN t.txn_type = 'SALE' THEN a.v ELSE 0"
        " END) s, sum(CASE WHEN t.txn_type = 'RETURN' THEN a.v ELSE 0 END) r FROM"
        " pos.transactions t JOIN (SELECT txn_id, sum(quantity * unit_price - discount_amount) v"
        " FROM pos.transaction_lines GROUP BY 1) a USING (txn_id) WHERE t.channel = 'STORE'"
        " AND t.store_id IS NOT NULL AND t.payment_method = 'CASH' GROUP BY 1, 2"
    )
    counts = (
        "SELECT store_id, business_date, sum(cash_sales) s, sum(cash_refunds) r"
        " FROM pos.cash_counts GROUP BY 1, 2"
    )
    assert (
        scalar(
            seeded,
            f"SELECT count(*) FROM ({sales}) a FULL JOIN ({counts}) b USING (store_id,"
            " business_date) WHERE coalesce(a.s, 0) <> coalesce(b.s, 0)"
            " OR coalesce(a.r, 0) <> coalesce(b.r, 0)",
        )
        == 0
    )
    assert scalar(seeded, "SELECT count(*) FROM pos.cash_counts WHERE difference <> 0")
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM (SELECT sum(amount) b FROM pos.gift_card_ledger GROUP BY"
            " card_id) x WHERE b < 0",
        )
        == 0
    )
    receipts = (
        "SELECT t.txn_id, sum(quantity * unit_price - discount_amount) v FROM pos.transactions t"
        " JOIN pos.transaction_lines USING (txn_id) WHERE t.payment_method = 'GIFT_CARD'"
        " AND t.txn_type = 'SALE' GROUP BY 1"
    )
    redeemed = "SELECT txn_id, -amount FROM pos.gift_card_ledger WHERE entry_type = 'REDEEM'"
    assert scalar(seeded, f"SELECT count(*) FROM (({redeemed}) EXCEPT ({receipts})) x") == 0
    assert scalar(seeded, f"SELECT count(*) FROM (({receipts}) EXCEPT ({redeemed})) x") == 0
    assert scalar(
        seeded, "SELECT count(*) FROM pos.transactions WHERE payment_method = 'GIFT_CARD'"
    )
    # a gift card sale is never a receipt
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM pos.gift_card_ledger e JOIN pos.transactions t ON"
            " t.txn_id = e.card_id",
        )
        == 0
    )


def test_phase12_o2o_terms_and_gift_constraints_reject_bad_rows(seeded):
    import psycopg

    def rejected(sql: str) -> bool:
        try:
            with seeded.conn.transaction():
                seeded.conn.execute(sql)
        except psycopg.errors.CheckViolation:
            return True
        return False

    assert rejected("UPDATE pos.transactions SET return_channel = 'DRONE'")
    assert rejected(
        "UPDATE pos.transactions SET order_origin = 'WEB' WHERE txn_id ="
        " (SELECT min(txn_id) FROM pos.transactions WHERE txn_type = 'RETURN')"
    )
    assert rejected("UPDATE inventory.lost_sales SET lost_units = 0")
    assert rejected(
        "UPDATE merch.product_terms SET commission_pct = NULL WHERE purchase_type = 'CONSIGNMENT'"
    )
    assert rejected(
        "UPDATE merch.product_terms SET purchase_type = 'OUTRIGHT' WHERE purchase_type ="
        " 'CONSIGNMENT'"
    )
    assert rejected("UPDATE merch.supplier_income SET income_type = 'BRIBE'")
    assert rejected(
        "UPDATE merch.supplier_income SET status = 'SETTLED', settled_date = NULL WHERE income_id ="
        " (SELECT min(income_id) FROM merch.supplier_income WHERE status = 'INVOICED')"
    )
    assert rejected("UPDATE pos.cash_counts SET counted_cash = counted_cash + 1")
    assert rejected("UPDATE pos.gift_card_ledger SET amount = 5 WHERE entry_type = 'REDEEM'")
    assert rejected("UPDATE pos.gift_cards SET card_type = 'VOUCHER'")
    assert rejected("UPDATE pos.gift_cards SET status = 'LOST'")


def test_holiday_and_fiscal_calendars_fill_and_drive_the_closures(seeded):
    assert scalar(seeded, "SELECT count(*) FROM mdm.holidays") == 215
    assert scalar(seeded, "SELECT count(*) FROM mdm.fiscal_calendar") == 1095
    assert scalar(seeded, "SELECT count(DISTINCT holiday_type) FROM mdm.holidays") == 4
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM mdm.fiscal_calendar f JOIN mdm.calendar c USING (date)"
            " WHERE f.fiscal_week_start <> c.retail_week",
        )
        == 0
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM mdm.fiscal_calendar WHERE comparable_date_ly IS NOT NULL"
            " AND (date - comparable_date_ly NOT IN (364, 371)"
            " OR extract(isodow FROM comparable_date_ly) <> weekday)",
        )
        == 0
    )
    # stores are closed on Idul Fitri 2025 (31 March, 1 April): no store receipts, no visitors
    closed = "SELECT holiday_date FROM mdm.holidays WHERE is_store_closed"
    assert scalar(seeded, f"SELECT count(*) FROM ({closed}) x") == 6
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM pos.transactions WHERE channel = 'STORE'"
            f" AND business_date IN ({closed})",
        )
        == 0
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM pos.store_traffic WHERE visitors > 0"
            f" AND business_date IN ({closed})",
        )
        == 0
    )
    assert scalar(
        seeded,
        "SELECT count(*) FROM pos.transactions WHERE channel = 'ONLINE' AND business_date ="
        " DATE '2025-03-31'",
    )


def test_vouchers_are_redeemed_on_the_receipt_they_discount(seeded):
    assert scalar(seeded, "SELECT count(*) FROM crm.voucher_redemptions") > 0
    # status follows the redemptions, one redemption per voucher, by the voucher's member
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM crm.vouchers v LEFT JOIN crm.voucher_redemptions r"
            " USING (voucher_id) WHERE (v.status = 'REDEEMED') <> (r.voucher_id IS NOT NULL)",
        )
        == 0
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM crm.voucher_redemptions r JOIN crm.vouchers v USING (voucher_id)"
            " JOIN pos.transactions t USING (txn_id) WHERE t.customer_id <> v.customer_id"
            " OR t.txn_type <> 'SALE' OR t.channel <> r.redemption_channel"
            " OR r.business_date <= v.issue_date OR r.business_date > v.expiry_date",
        )
        == 0
    )
    # the discount is part of the receipt's line discounts (promo-free lines)
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM crm.voucher_redemptions r WHERE r.discount_amount >"
            " (SELECT coalesce(sum(discount_amount), 0) FROM pos.transaction_lines l"
            "  WHERE l.txn_id = r.txn_id AND l.promo_id IS NULL)",
        )
        == 0
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM pos.transaction_lines"
            " WHERE discount_amount > quantity * unit_price",
        )
        == 0
    )
    # the lakehouse role can read both tables, and a bad voucher is rejected
    with pytest.raises(Exception, match="check"):
        seeded.conn.execute("UPDATE crm.vouchers SET status = 'LOST'")
