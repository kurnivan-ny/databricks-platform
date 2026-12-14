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
            " AND t.business_date = w.business_date)"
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
    assert scalar(seeded, "SELECT count(DISTINCT payment_method) FROM pos.transactions") == 5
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
