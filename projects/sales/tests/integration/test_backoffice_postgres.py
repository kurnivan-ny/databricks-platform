"""The simulator and its back-office SQL against a real PostgreSQL (never Neon).

Runs only when PG_TEST_URL points at a throw-away Postgres superuser connection, e.g. the
CI job "Simulator SQL (Postgres)" (a postgres:16 service) or a local portable Postgres:

    export PG_TEST_URL=postgresql://postgres@localhost:5432/postgres
    pytest projects/sales/tests/integration

Each test starts from an empty database: the schemas pos, inventory and finance and the
migration log are dropped first.
"""

import os
from datetime import date, datetime
from decimal import Decimal

import pytest

URL = os.environ.get("PG_TEST_URL")
pytestmark = pytest.mark.skipif(not URL, reason="PG_TEST_URL not set (needs a test Postgres)")

START, NOW = date(2025, 12, 1), datetime(2026, 1, 14, 15, 0)  # Wednesday afternoon


@pytest.fixture
def db():
    from sales.oltp.postgres import PostgresPos

    pos = PostgresPos.connect(URL)
    for statement in (
        "DROP SCHEMA IF EXISTS finance CASCADE",
        "DROP SCHEMA IF EXISTS inventory CASCADE",
        "DROP SCHEMA IF EXISTS pos CASCADE",
        "DROP TABLE IF EXISTS public.schema_migrations",
    ):
        pos.conn.execute(statement)
    for role in ("lakehouse_ro", "lakehouse_reader"):  # created by hand on Neon (runbook)
        pos.conn.execute(
            f"DO $$ BEGIN CREATE ROLE {role} NOLOGIN;"
            " EXCEPTION WHEN duplicate_object THEN NULL; END $$"
        )
    yield pos
    pos.close()


@pytest.fixture
def seeded(db):
    from sales.generator import GeneratorConfig
    from sales.oltp import simulator

    summary = simulator.seed(db, START, NOW, GeneratorConfig())
    return db, summary


def scalar(db, sql, *params):
    return db.conn.execute(sql, params).fetchone()[0]


def test_migrations_create_readable_back_office_schemas(seeded):
    db, summary = seeded
    assert summary.migrations[-2:] == ["V004__inventory_schema", "V005__finance_schema"]
    for table in (
        "inventory.stock_movements",
        "inventory.stock_on_hand",
        "finance.store_expenses",
        "finance.sales_budget",
    ):
        assert scalar(db, "SELECT has_table_privilege('lakehouse_ro', %s, 'SELECT')", table)
        assert not scalar(db, "SELECT has_table_privilege('lakehouse_ro', %s, 'INSERT')", table)


def test_every_pos_line_moves_stock_once(seeded):
    db, _ = seeded
    lines = scalar(
        db,
        "SELECT count(*) FROM pos.transaction_lines l JOIN pos.transactions t USING (txn_id)"
        " WHERE t.store_id IS NOT NULL",
    )
    moves = scalar(
        db,
        "SELECT count(*) FROM inventory.stock_movements WHERE movement_type IN ('SALE','RETURN')",
    )
    assert lines > 1000 and moves == lines
    wrong_sign = scalar(
        db,
        "SELECT count(*) FROM inventory.stock_movements"
        " WHERE (movement_type = 'SALE' AND quantity >= 0)"
        "    OR (movement_type IN ('RETURN', 'RECEIPT', 'OPENING') AND quantity <= 0)",
    )
    assert wrong_sign == 0


def test_opening_stock_and_weekly_receipts(seeded):
    db, _ = seeded
    pairs = scalar(
        db,
        "SELECT count(DISTINCT (store_id, product_id)) FROM inventory.stock_movements"
        " WHERE movement_type = 'SALE'",
    )
    assert (
        scalar(db, "SELECT count(*) FROM inventory.stock_movements WHERE movement_type = 'OPENING'")
        == pairs
    )
    receipts = db.conn.execute(
        "SELECT business_date, quantity FROM inventory.stock_movements"
        " WHERE movement_type = 'RECEIPT'"
    ).fetchall()
    assert receipts
    assert all(d.isoweekday() == 1 and d <= NOW.date() for d, _ in receipts)  # Mondays, past
    assert all(q % 6 == 0 for _, q in receipts)  # whole cases
    # last Monday's delivery is the week before's net sales, rounded to cases
    expected = scalar(
        db,
        "SELECT sum(round(-q / 6.0) * 6) FROM ("
        " SELECT store_id, product_id, sum(quantity) AS q FROM inventory.stock_movements"
        " WHERE movement_type IN ('SALE','RETURN') AND business_date BETWEEN %s AND %s"
        " GROUP BY 1, 2 HAVING round(-sum(quantity) / 6.0) > 0) x",
        date(2026, 1, 5),
        date(2026, 1, 11),
    )
    delivered = scalar(
        db,
        "SELECT sum(quantity) FROM inventory.stock_movements"
        " WHERE movement_type = 'RECEIPT' AND business_date = %s",
        date(2026, 1, 12),
    )
    assert delivered == expected


def test_stock_on_hand_is_the_sum_of_movements(seeded):
    db, _ = seeded
    mismatches = scalar(
        db,
        "SELECT count(*) FROM inventory.stock_on_hand h JOIN ("
        " SELECT store_id, product_id, sum(quantity) AS q FROM inventory.stock_movements"
        " GROUP BY 1, 2) m USING (store_id, product_id) WHERE h.quantity <> m.q",
    )
    assert mismatches == 0
    assert scalar(db, "SELECT count(*) FROM inventory.stock_on_hand") > 0


def test_expenses_per_store_month_and_category(seeded):
    db, _ = seeded
    rows = db.conn.execute(
        "SELECT e.category, e.amount, s.selling_area_m2 FROM finance.store_expenses e"
        " JOIN pos.stores s USING (store_id)"
        " WHERE e.store_id = 'S001' AND e.expense_month = DATE '2025-12-01'"
    ).fetchall()
    by_category = {c: (a, area) for c, a, area in rows}
    assert set(by_category) == {"RENT", "STAFF", "UTILITIES", "MARKETING"}
    amount, area = by_category["RENT"]
    assert amount == Decimal(area) * 25
    assert by_category["UTILITIES"][0] == round(Decimal(area) * Decimal("4.8"), 2)  # winter
    assert by_category["STAFF"][0] > 4500 and by_category["MARKETING"][0] > 0
    months = scalar(db, "SELECT count(DISTINCT expense_month) FROM finance.store_expenses")
    assert months == 2  # Dec 2025 and the accruing Jan 2026


def test_budget_is_last_years_month_plus_5_percent(seeded):
    db, _ = seeded
    budget = scalar(
        db,
        "SELECT budget_net_sales FROM finance.sales_budget"
        " WHERE store_id = 'S001' AND budget_month = DATE '2026-12-01'",
    )
    last_year = scalar(
        db,
        "SELECT sum(CASE WHEN t.txn_type = 'SALE'"
        " THEN l.quantity * l.unit_price - l.discount_amount"
        " ELSE -(l.quantity * l.unit_price - l.discount_amount) END)"
        " FROM pos.transaction_lines l JOIN pos.transactions t USING (txn_id)"
        " WHERE t.store_id = 'S001'"
        " AND t.business_date BETWEEN DATE '2025-12-01' AND DATE '2025-12-31'",
    )
    assert budget == round(last_year * Decimal("1.05"), 2)
    # only months with last-year sales get a budget: Dec 2026 (data starts Dec 2025)
    assert scalar(db, "SELECT count(DISTINCT budget_month) FROM finance.sales_budget") == 1


def test_back_office_sync_is_idempotent_and_tick_moves_new_sales(seeded):
    from sales.generator import GeneratorConfig
    from sales.oltp import simulator

    db, _ = seeded
    again = db.sync_back_office(NOW.date())
    assert set(again.values()) == {0}, again

    later = simulator.tick(db, datetime(2026, 1, 14, 19, 0), GeneratorConfig())
    assert later.transactions > 0
    assert later.back_office["inventory sale/return movements"] > 0
    assert later.back_office["inventory stock on hand"] > 0
    assert later.back_office["finance sales budget"] == 0  # budgets never change
