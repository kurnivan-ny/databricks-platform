"""The simulator against a real PostgreSQL (never Neon).

Runs only when PG_TEST_URL points at a throw-away Postgres superuser connection, e.g.

    export PG_TEST_URL=postgresql://postgres@localhost:5433/postgres
    pytest simulator/tests/integration

Each test starts from an empty database: all schemas and the migration log are dropped first.
"""

import os
from datetime import date, datetime

import pytest

URL = os.environ.get("PG_TEST_URL")
pytestmark = pytest.mark.skipif(not URL, reason="PG_TEST_URL not set (needs a test Postgres)")

SCHEMAS = ("pos", "mdm", "merch", "crm", "inventory", "scm", "hr", "finance")
START = date(2025, 1, 1)
END = datetime(2025, 2, 3)  # 33 complete days: all of January plus 2 February days


@pytest.fixture
def db():
    from simulator.db import Postgres

    pg = Postgres.connect(URL)
    for schema in SCHEMAS:
        pg.conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    pg.conn.execute("DROP TABLE IF EXISTS public.schema_migrations")
    pg.conn.execute(
        "DO $$ BEGIN CREATE ROLE lakehouse_ro NOLOGIN;"
        " EXCEPTION WHEN duplicate_object THEN NULL; END $$"
    )
    yield pg
    pg.close()


@pytest.fixture
def seeded(db):
    from simulator import engine

    engine.seed(db, START, END)
    return db


def scalar(db, sql, *params):
    return db.conn.execute(sql, params).fetchone()[0]


def counts(db):
    from simulator.tables import TABLES

    return {t.name: scalar(db, f"SELECT count(*) FROM {t.name}") for t in TABLES}


def test_migrations_create_every_schema_readable_by_lakehouse_ro(db):
    from simulator import engine
    from simulator.migrations import discover
    from simulator.tables import TABLES

    assert len(engine.migrate(db)) == len(discover())
    assert engine.migrate(db) == []
    for table in TABLES:
        assert scalar(db, "SELECT has_table_privilege('lakehouse_ro', %s, 'SELECT')", table.name)
    assert not scalar(db, "SELECT has_table_privilege('lakehouse_ro', 'pos.stores', 'INSERT')")


def test_touch_trigger_moves_updated_at_only_on_change(seeded):
    before = scalar(seeded, "SELECT updated_at FROM mdm.stores WHERE store_id = 'S001'")
    seeded.conn.execute("UPDATE mdm.stores SET store_name = 'Renamed' WHERE store_id = 'S001'")
    assert scalar(seeded, "SELECT updated_at FROM mdm.stores WHERE store_id = 'S001'") > before


def test_seed_writes_every_part_a_domain(seeded):
    rows = counts(seeded)
    for table in (
        "mdm.stores", "mdm.products", "mdm.calendar", "pos.transactions", "pos.transaction_lines",
        "pos.store_traffic", "pos.web_traffic", "merch.price_history", "merch.assortment",
        "crm.customers", "crm.loyalty_ledger", "inventory.stock_movements",
        "inventory.stock_on_hand", "inventory.lost_sales", "hr.employees", "hr.shifts",
        "finance.store_expenses", "finance.dc_expenses",
    ):  # fmt: skip
        assert rows[table] > 0, table
    assert scalar(seeded, "SELECT count(*) FROM pos.stores") == scalar(
        seeded, "SELECT count(*) FROM mdm.stores"
    )


def test_online_store_and_online_orders_follow_the_alignment_rules(seeded):
    s900 = seeded.query(
        "SELECT region, city, selling_area_m2, is_virtual, dc_id, open_date"
        " FROM mdm.stores WHERE store_id = 'S900'"
    )[0]
    assert s900 == (None, None, None, True, None, date(2025, 1, 1))
    assert scalar(seeded, "SELECT count(*) FROM mdm.stores WHERE store_id LIKE 'DC%%'") == 0
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM pos.transactions WHERE channel = 'STORE'"
            " AND store_id IN ('S900')",
        )
        == 0
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM pos.transactions WHERE channel = 'ONLINE' AND store_id = 'S900'",
        )
        > 0
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM pos.transactions WHERE fulfillment_type ="
            " 'CLICK_COLLECT' AND store_id = 'S900'",
        )
        == 0
    )


def test_stock_ledger_matches_sales_and_never_goes_negative(seeded):
    assert scalar(seeded, "SELECT count(*) FROM inventory.stock_on_hand WHERE quantity < 0") == 0
    for txn_type, movement in (("SALE", "SALE"), ("RETURN", "RETURN")):
        units = scalar(
            seeded,
            "SELECT sum(l.quantity) FROM pos.transaction_lines l JOIN pos.transactions t"
            " USING (txn_id) WHERE t.txn_type = %s AND t.store_id IS NOT NULL",
            txn_type,
        )
        moved = scalar(
            seeded,
            "SELECT abs(sum(quantity)) FROM inventory.stock_movements WHERE movement_type = %s",
            movement,
        )
        assert units == moved
    signs = dict(seeded.query(
        "SELECT movement_type, sign(min(quantity)) * 10 + sign(max(quantity))"
        " FROM inventory.stock_movements GROUP BY 1"
    ))  # fmt: skip
    assert signs["SALE"] == -11 and signs["RETURN"] == 11 and signs["OPENING"] == 11
    on_hand = scalar(seeded, "SELECT sum(quantity) FROM inventory.stock_on_hand")
    assert on_hand == scalar(seeded, "SELECT sum(quantity) FROM inventory.stock_movements")


def test_staff_expense_is_worked_hours_times_rate(seeded):
    staff = scalar(
        seeded,
        "SELECT amount FROM finance.store_expenses WHERE store_id = 'S001'"
        " AND expense_month = '2025-01-01' AND category = 'STAFF'",
    )
    expected = scalar(
        seeded,
        "SELECT round(sum((extract(epoch FROM s.actual_end - s.actual_start) / 3600.0"
        " + s.overtime_hours * 0.5) * e.hourly_rate), 2) FROM hr.shifts s JOIN hr.employees e"
        " USING (employee_id) WHERE s.location_id = 'S001' AND s.status = 'WORKED'"
        " AND s.work_date < '2025-02-01'",
    )
    assert staff == expected and staff > 0


def test_rerunning_changes_nothing_and_a_tick_resumes(seeded):
    from simulator import engine

    before = counts(seeded)
    engine.seed(seeded, START, END)  # resumes at the last day
    engine.tick(seeded, END)
    after = counts(seeded)
    for table in (
        "pos.transactions", "pos.transaction_lines", "inventory.stock_movements",
        "inventory.lost_sales", "crm.loyalty_ledger", "hr.shifts", "crm.campaign_responses",
    ):  # fmt: skip
        assert after[table] == before[table], table


def test_today_appears_gradually_and_stock_is_written_when_the_day_is_over(seeded):
    from simulator import engine

    last = scalar(seeded, "SELECT max(business_date) FROM pos.transactions")
    noon = datetime(2025, 2, 3, 12, 0)
    engine.tick(seeded, noon)
    morning = scalar(
        seeded, "SELECT count(*) FROM pos.transactions WHERE business_date = %s", date(2025, 2, 3)
    )
    assert (
        morning > 0
        and max(
            r[0]
            for r in seeded.query(
                "SELECT txn_ts FROM pos.transactions WHERE business_date = '2025-02-03'"
            )
        )
        <= noon
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM inventory.stock_movements WHERE business_date = '2025-02-03'",
        )
        == 0
    )
    engine.tick(seeded, datetime(2025, 2, 4))
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM pos.transactions WHERE business_date = %s",
            date(2025, 2, 3),
        )
        > morning
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM inventory.stock_movements WHERE business_date = '2025-02-03'",
        )
        > 0
    )
    assert last == date(2025, 2, 2)


def test_every_receipt_traces_to_an_order_and_no_stock_comes_from_nothing(seeded):
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM inventory.stock_movements m WHERE movement_type = 'RECEIPT'"
            " AND NOT EXISTS (SELECT 1 FROM scm.delivery_orders d WHERE d.do_id = m.source_ref)",
        )
        == 0
    )
    assert (
        scalar(
            seeded,
            "SELECT count(*) FROM inventory.stock_movements m WHERE movement_type = 'DC_RECEIPT'"
            " AND NOT EXISTS (SELECT 1 FROM scm.purchase_orders p WHERE p.po_id = m.source_ref)",
        )
        == 0
    )
    assert scalar(seeded, "SELECT count(*) FROM inventory.stock_on_hand WHERE quantity < 0") == 0
    shipped = scalar(
        seeded, "SELECT sum(shipped_qty) FROM scm.do_lines WHERE received_qty IS NOT NULL"
    )
    received = scalar(seeded, "SELECT sum(received_qty) FROM scm.do_lines")
    assert received <= shipped * 1.02


def test_supply_chain_tables_are_filled_and_consistent(seeded):
    rows = counts(seeded)
    for table in (
        "scm.store_orders", "scm.delivery_orders", "scm.do_lines", "scm.outbound_events",
        "scm.purchase_orders", "scm.po_lines", "scm.inbound_events", "scm.fulfillment_orders",
        "scm.manpower_shifts", "scm.sla", "scm.targets", "inventory.stock_counts",
    ):  # fmt: skip
        assert rows[table] > 0, table
    online = scalar(
        seeded,
        "SELECT count(*) FROM pos.transactions WHERE channel = 'ONLINE' AND txn_type = 'SALE'",
    )
    assert rows["scm.fulfillment_orders"] == online
    lost = scalar(seeded, "SELECT sum(lost_units) FROM inventory.lost_sales")
    sold = scalar(
        seeded, "SELECT -sum(quantity) FROM inventory.stock_movements WHERE movement_type = 'SALE'"
    )
    assert lost / (lost + sold) < 0.08


def test_resuming_a_seeded_database_changes_nothing_in_flight(db):
    from simulator import engine

    engine.seed(db, START, datetime(2025, 1, 21))
    engine.seed(db, START, datetime(2025, 2, 3))
    resumed = counts(db)
    for schema in SCHEMAS:
        db.conn.execute(f"DROP SCHEMA {schema} CASCADE")
    db.conn.execute("DROP TABLE public.schema_migrations")
    engine.seed(db, START, datetime(2025, 2, 3))
    assert counts(db) == resumed
