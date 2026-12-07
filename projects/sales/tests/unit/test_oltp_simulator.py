import re
from datetime import date, datetime
from decimal import Decimal

import pytest
from sales.generator import GeneratorConfig, generate_traffic
from sales.oltp import simulator
from sales.oltp.__main__ import parse_args
from sales.oltp.migrations import MIGRATIONS_DIR, Migration, discover, pending
from sales.oltp.simulator import DayRows, Mutation, catalogue, plan_day, plan_mutations
from sales.reference_data import PRODUCTS, STORES

CONFIG = GeneratorConfig()
DAY = date(2026, 6, 13)


class FakePos:
    """In-memory stand-in for PostgresPos with the same insert-if-missing semantics."""

    def __init__(self):
        self.migrations: dict[str, str] = {}
        self.stores: dict[str, dict] = {}
        self.product_rows: dict[str, dict] = {}
        self.traffic: dict[tuple, int] = {}
        self.txns: dict[str, tuple] = {}
        self.lines: dict[tuple, tuple] = {}
        self.back_office_days: list = []

    def applied_migrations(self):
        return dict(self.migrations)

    def apply_migration(self, migration: Migration):
        self.migrations[migration.version] = migration.checksum

    def insert_reference(self, stores, products):
        for s in stores:
            self.stores.setdefault(s["store_id"], s)
        for p in products:
            self.product_rows.setdefault(p["product_id"], dict(p, is_deleted=False))

    def products(self):
        return [dict(p) for _, p in sorted(self.product_rows.items())]

    def last_business_date(self):
        return max((t[2] for t in self.txns.values()), default=None)

    def write_day(self, rows: DayRows):
        traffic = 0
        for store_id, day, visitors in rows.traffic:
            if self.traffic.get((store_id, day)) != visitors:
                self.traffic[(store_id, day)] = visitors
                traffic += 1
        new_txns = [t for t in rows.transactions if t[0] not in self.txns]
        self.txns.update({t[0]: t for t in new_txns})
        new_lines = [ln for ln in rows.lines if (ln[0], ln[1]) not in self.lines]
        self.lines.update({(ln[0], ln[1]): ln for ln in new_lines})
        return traffic, len(new_txns), len(new_lines)

    def apply_mutation(self, mutation: Mutation):
        row = self.product_rows[mutation.product_id]
        if mutation.kind == "price":
            row["unit_price"] = mutation.unit_price
        else:
            row["is_deleted"] = mutation.kind == "discontinue"

    def sync_back_office(self, today):
        self.back_office_days.append(today)
        return {"inventory stock on hand": 0}


# ------------------------------------------------------------------ migrations


def test_migrations_are_ordered_and_named():
    migrations = discover()
    assert [m.version for m in migrations] == sorted(m.version for m in migrations)
    assert [m.version for m in migrations][:2] == ["001", "002"]


def test_schema_has_audit_columns_triggers_and_soft_delete():
    sql = (MIGRATIONS_DIR / "V001__pos_schema.sql").read_text(encoding="utf-8")
    tables = re.findall(r"CREATE TABLE pos\.(\w+)", sql)
    assert tables == ["stores", "products", "store_traffic", "transactions", "transaction_lines"]
    for table in tables:
        assert f"BEFORE UPDATE ON pos.{table}" in sql, table
    for table in tables:
        block = sql.split(f"CREATE TABLE pos.{table} ")[1].split(");")[0]
        for column in ("created_at", "updated_at"):
            assert re.search(rf"{column}\s+timestamptz\s+NOT NULL DEFAULT now\(\)", block), table
        soft_delete = "is_deleted" in block and "deleted_at" in block
        assert soft_delete == (table in ("stores", "products")), table


def test_lakehouse_role_is_read_only_on_pos():
    sql = (MIGRATIONS_DIR / "V003__lakehouse_ro_grants.sql").read_text(encoding="utf-8")
    assert "GRANT SELECT ON ALL TABLES IN SCHEMA pos TO lakehouse_ro" in sql
    assert "ALTER DEFAULT PRIVILEGES IN SCHEMA pos GRANT SELECT ON TABLES TO lakehouse_ro" in sql


def test_migrations_never_grant_write_access_or_roles():
    for migration in discover():
        sql = "\n".join(
            line for line in migration.sql.splitlines() if not line.lstrip().startswith("--")
        )
        assert not re.search(r"GRANT\s+(INSERT|UPDATE|DELETE|TRUNCATE|ALL)\b", sql), migration.name
        assert not re.search(r"\bGRANT\s+\w+\s+TO\b", sql), migration.name  # role membership
        assert "neon_superuser" not in sql, migration.name


def test_pending_skips_applied_and_rejects_edited_or_unknown():
    a, b = Migration("001", "a", "select 1"), Migration("002", "b", "select 2")
    assert pending([a, b], {"001": a.checksum}) == [b]
    with pytest.raises(ValueError, match="edited"):
        pending([a, b], {"001": "different"})
    with pytest.raises(ValueError, match="does not know"):
        pending([a], {"001": a.checksum, "009": "x"})


# ------------------------------------------------------------------ planning


def test_past_day_is_complete_and_consistent():
    rows = plan_day(DAY, datetime(2026, 6, 14, 8), PRODUCTS, CONFIG)
    expected = {s.store_id: generate_traffic(s, DAY, CONFIG) for s in STORES}
    assert {(t[0], t[2]) for t in rows.traffic} == {
        (sid, r["visitors"]) for sid, r in expected.items() if r
    }
    txn_ids = {t[0] for t in rows.transactions}
    assert {ln[0] for ln in rows.lines} == txn_ids
    assert all(isinstance(ln[4], Decimal) for ln in rows.lines)


def test_today_only_has_receipts_up_to_now_and_partial_traffic():
    full = plan_day(DAY, datetime(2026, 6, 14, 8), PRODUCTS, CONFIG)
    midday = plan_day(DAY, datetime(2026, 6, 13, 15), PRODUCTS, CONFIG)
    assert 0 < len(midday.transactions) < len(full.transactions)
    assert all(t[3] <= datetime(2026, 6, 13, 15) for t in midday.transactions)
    full_visitors = {t[0]: t[2] for t in full.traffic}
    for store_id, _, visitors in midday.traffic:
        assert visitors == round(full_visitors[store_id] * 0.5)  # 15:00 is half of 09-21


def test_nothing_before_opening_or_in_the_future():
    assert plan_day(DAY, datetime(2026, 6, 13, 8, 59), PRODUCTS, CONFIG) == DayRows()
    assert plan_day(DAY, datetime(2026, 6, 12, 23), PRODUCTS, CONFIG) == DayRows()


def test_discontinued_products_are_not_sold_and_live_prices_are_used():
    rows = [p.to_record() | {"is_deleted": p.product_id == "P001"} for p in PRODUCTS]
    rows[1]["unit_price"] = Decimal("61.50")  # P002 repriced in the OLTP system
    products = catalogue(rows)
    day = plan_day(DAY, datetime(2026, 6, 14), products, CONFIG)
    sold = {ln[2] for ln in day.lines}
    assert "P001" not in sold
    assert {ln[4] for ln in day.lines if ln[2] == "P002"} == {Decimal("61.50")}


def test_mutations_are_deterministic_and_keep_enough_products_active():
    products = [p.to_record() | {"is_deleted": False} for p in PRODUCTS]
    hours = [datetime(2026, 6, d, h) for d in range(1, 29) for h in range(9, 22)]
    plans = [plan_mutations(now, products, CONFIG) for now in hours]
    assert plans == [plan_mutations(now, products, CONFIG) for now in hours]
    kinds = {m.kind for plan in plans for m in plan}
    assert {"price", "discontinue"} <= kinds
    for plan in plans:
        for m in plan:
            if m.kind == "price":
                old = next(p["unit_price"] for p in products if p["product_id"] == m.product_id)
                assert 0.9 < float(m.unit_price) / old < 1.1

    few = [dict(p, is_deleted=i >= simulator.MIN_ACTIVE_PRODUCTS) for i, p in enumerate(products)]
    for now in hours:
        assert all(m.kind != "discontinue" for m in plan_mutations(now, few, CONFIG))


# ------------------------------------------------------------------ commands


def test_seed_is_idempotent_and_tick_adds_the_new_hours():
    db = FakePos()
    start, first = date(2026, 6, 1), datetime(2026, 6, 13, 12)
    summary = simulator.seed(db, start, first, CONFIG)
    assert summary.migrations == [
        "V001__pos_schema",
        "V002__lakehouse_reader_grants",
        "V003__lakehouse_ro_grants",
        "V004__inventory_schema",
        "V005__finance_schema",
    ]
    assert summary.days == 13 and summary.transactions > 0 and summary.lines > 0

    again = simulator.seed(db, start, first, CONFIG)
    assert (again.migrations, again.transactions, again.lines, again.traffic_rows) == ([], 0, 0, 0)

    later = simulator.tick(db, datetime(2026, 6, 13, 16), CONFIG)
    assert later.days == 1  # only today is re-synced
    assert later.transactions > 0 and later.traffic_rows == 6  # every store's counter grew
    assert db.last_business_date() == DAY
    # the back office is derived after every seed and tick, as of the simulated day
    assert db.back_office_days == [first.date(), first.date(), DAY]


def test_tick_catches_up_missed_days():
    db = FakePos()
    simulator.seed(db, date(2026, 6, 1), datetime(2026, 6, 10, 22), CONFIG)
    summary = simulator.tick(db, datetime(2026, 6, 13, 10), CONFIG)
    assert summary.days == 4  # 10th (re-check) .. 13th
    assert db.last_business_date() == DAY


def test_tick_requires_seed():
    with pytest.raises(RuntimeError, match="seed"):
        simulator.tick(FakePos(), datetime(2026, 6, 13, 12), CONFIG)


def test_cli_defaults():
    args = parse_args(["tick"])
    assert (args.command, args.start_date, args.now) == ("tick", date(2025, 8, 1), None)
    assert parse_args(["seed", "--now", "2026-06-13T15:00"]).now == datetime(2026, 6, 13, 15)


def test_backfill_writes_one_transaction_per_batch_of_days_and_reports_progress():
    class CountingPos(FakePos):
        writes = 0

        def write_day(self, rows):
            CountingPos.writes += 1
            return super().write_day(rows)

    db, messages = CountingPos(), []
    summary = simulator.seed(
        db, date(2026, 1, 1), datetime(2026, 4, 30, 22), CONFIG, progress=messages.append
    )
    assert summary.days == 120
    assert CountingPos.writes == 4 == len(messages)  # ceil(120 / 31): remote round trips stay low
    assert messages[-1].endswith("(120/120 days)")


def test_ipv4_address_resolves_names_and_skips_sockets_and_lists():
    from sales.oltp.postgres import ipv4_address

    assert ipv4_address("127.0.0.1") == "127.0.0.1"
    assert ipv4_address("localhost") in ("127.0.0.1", None)
    assert ipv4_address(None) is None
    assert ipv4_address("/var/run/postgresql") is None
    assert ipv4_address("a.example,b.example") is None
    assert ipv4_address("no-such-host.invalid") is None
