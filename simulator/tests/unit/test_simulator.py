"""Unit tests (no database): determinism, stock cap, ledger signs, schedules, write model."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from simulator import engine, people, schedule
from simulator import reference as ref
from simulator.ledger import StockLedger
from simulator.migrations import discover, pending
from simulator.model import DayContext
from simulator.steps import STEPS
from simulator.tables import TABLE_BY_NAME, TABLES, Out
from simulator.world import World

DAY1 = date(2025, 1, 1)


def run_days(days: int, start: date = DAY1) -> tuple[World, Out]:
    world, out = World(), Out()
    out.known = world.known
    now = datetime.combine(start + timedelta(days=days), datetime.min.time())
    for i in range(days):
        engine.simulate_day(world, out, start + timedelta(days=i), now, is_last=i == days - 1)
    return world, out


def snapshot(out: Out) -> dict[str, list[tuple]]:
    return {t.name: sorted(map(repr, out.rows(t.name))) for t in TABLES}


def test_twelve_steps_in_contract_order():
    assert [s.number for s in STEPS] == list(range(1, 13))


def test_same_days_write_the_same_rows():
    assert snapshot(run_days(9)[1]) == snapshot(run_days(9)[1])


def test_first_week_writes_every_part_a_domain():
    _, out = run_days(8)
    for table in (
        "mdm.stores", "mdm.products", "mdm.calendar", "pos.store_traffic", "pos.web_traffic",
        "pos.transactions", "pos.transaction_lines", "merch.price_history",
        "merch.assortment", "crm.customers", "crm.loyalty_ledger", "inventory.stock_movements",
        "inventory.stock_on_hand", "hr.employees", "hr.shifts",
    ):  # fmt: skip
        assert out.rows(table), table


def test_virtual_online_store_follows_the_alignment_rules():
    _, out = run_days(1)
    stores = {r[0]: r for r in out.rows("mdm.stores")}
    s900 = stores["S900"]  # store_id, name, region, city, area, open_date, is_virtual, dc_id
    assert s900[2:5] == (None, None, None)
    assert s900[5] == date(2025, 1, 1) and s900[6] is True and s900[7] is None
    assert all(not r[6] for k, r in stores.items() if k != "S900")
    dc_ids = {r[0] for r in out.rows("mdm.distribution_centers")}
    assert dc_ids == {"DC01", "DC02"} and not dc_ids & set(stores)


def test_online_orders_use_s900_unless_a_store_fulfils():
    _, out = run_days(5)
    online = [r for r in out.rows("pos.transactions") if r[6] == "ONLINE"]
    assert online
    for r in online:
        if r[8] == "CLICK_COLLECT":
            assert r[1] != "S900"
    assert any(r[1] == "S900" for r in online)
    stores = [r for r in out.rows("pos.transactions") if r[6] == "STORE" and r[1] is not None]
    assert stores and all(r[1] != "S900" for r in stores)


def test_sales_never_exceed_stock_and_record_lost_demand():
    world, out = run_days(1)  # day 1 sets up stock, assortment and the first receipts
    start_qty = {k: v for k, v in world.ledger.qty.items()}
    # empty one store's shelves, then trade a second day
    for key in list(world.ledger.qty):
        if key[0] == "S001":
            world.ledger.qty[key] = 0
    now = datetime(2025, 1, 3)
    ctx = DayContext(date(2025, 1, 2), now, world, out, True, True)
    for step in STEPS[:4]:
        step.run(ctx)
    assert not [t for t in ctx.data.txns if t.store_id == "S001" and t.txn_type == "SALE"]
    assert sum(u for (s, _), u in ctx.data.lost_units.items() if s == "S001") > 0
    assert all(v >= 0 for v in world.ledger.qty.values())
    assert start_qty  # the first day created stock


def test_lost_sales_rows_only_when_the_day_is_over():
    world, out = World(), Out()
    now = datetime(2025, 1, 1, 15, 0)  # mid-afternoon: day not complete
    ctx = engine.simulate_day(world, out, DAY1, now, is_last=True)
    assert not ctx.complete
    assert out.rows("pos.transactions") and not out.rows("inventory.stock_movements")
    assert all(r[3] <= now for r in out.rows("pos.transactions"))


def test_ledger_signs_and_clamping():
    ledger = StockLedger()
    ledger.receive("S001", "P001", 10, "OPENING", "o")
    assert ledger.sell("S001", "P001", 4) == 4
    assert ledger.sell("S001", "P001", 20) == 6  # capped by stock on hand
    assert ledger.sell("S001", "P001", 1) == 0
    ledger.restock_return("S001", "P001", 2)
    ledger.receive("DC01", "P001", 5, "DC_RECEIPT", "po1")
    assert ledger.remove("DC01", "P001", 9, "DC_ISSUE", "do1") == 5  # never below zero
    moves, touched = ledger.drain(DAY1)
    signs = {m.movement_type: m.quantity for m in moves}
    assert signs["OPENING"] == 10 and signs["SALE"] == -10 and signs["RETURN"] == 2
    assert signs["DC_RECEIPT"] == 5 and signs["DC_ISSUE"] == -5
    assert ("S001", "P001") in touched
    assert ledger.drain(DAY1) == ([], [])
    with pytest.raises(ValueError):
        ledger.receive("S001", "P001", 1, "SALE", "x")
    with pytest.raises(ValueError):
        ledger.remove("S001", "P001", 1, "RECEIPT", "x")


def test_ledger_window_matches_after_reload():
    a = StockLedger()
    a.receive("S001", "P001", 100, "OPENING", "o")
    a.sell("S001", "P001", 28)
    a.drain(DAY1)
    a.close_day()
    b = StockLedger()
    b.qty[("S001", "P001")] = 72
    b.set_history(("S001", "P001"), [0] * 26 + [28])
    assert a.avg_daily_sales("S001", "P001") == b.avg_daily_sales("S001", "P001") == 1.0


def test_schedules_are_pure_and_consistent():
    s006 = ref.STORE_BY_ID["S006"]
    assert not schedule.store_open(s006, date(2026, 2, 28)) and schedule.store_open(
        s006, s006.open_date
    )
    assert schedule.store_visible(s006, s006.open_date - timedelta(days=14))
    assert schedule.traffic_mean(ref.ONLINE_STORE, date(2025, 6, 1)) == 0
    p = ref.PRODUCT_BY_ID["P003"]
    assert schedule.shelf_price(p, date(2025, 1, 10))[1] == "MARKDOWN"
    assert schedule.shelf_price(p, date(2025, 4, 10))[1] == "LIST"
    assert schedule.list_price(p, date(2026, 6, 1)) == schedule.list_price(p, date(2026, 6, 1))
    assert schedule.list_price(p, date(2026, 6, 1))[0] > Decimal(0)


def test_people_plan():
    members = people.members()
    assert len(members) == 3000 and len({m.customer_id for m in members}) == 3000
    emps = people.employees()
    assert [e.employee_id for e in emps] == sorted(e.employee_id for e in emps)
    assert [e.hired_at for e in emps] == sorted(e.hired_at for e in emps)
    on_day = [e for e in emps if e.employed(date(2025, 6, 1))]
    assert 50 < len(on_day) < 220


def test_out_sends_only_changed_cached_rows_and_last_row_wins():
    out = Out()
    row = ("S001", "Central", "North", "Northport", 1200, date(2019, 3, 15), False, "DC01", False)
    assert out.upsert("mdm.stores", row)
    assert not out.upsert("mdm.stores", row)  # equals the known state now
    changed = (*row[:4], 1300, *row[5:])
    assert out.upsert("mdm.stores", changed)
    assert out.rows("mdm.stores") == [changed]
    out.upsert("hr.shifts", ("s", "e", "S001", DAY1, None, None, None, None, "WORKED", 0))
    out.upsert("hr.shifts", ("s", "e", "S001", DAY1, None, None, None, None, "SICK", 0))
    assert len(out.rows("hr.shifts")) == 1 and out.rows("hr.shifts")[0][8] == "SICK"


def test_table_rows_match_their_columns():
    _, out = run_days(3)
    for table in TABLES:
        for row in out.rows(table.name):
            assert len(row) == len(table.columns), table.name


def test_migrations_are_one_clean_ordered_set():
    migrations = discover()
    assert [m.version for m in migrations] == [f"{i:03d}" for i in range(1, len(migrations) + 1)]
    assert pending(migrations, {}) == migrations
    schemas = {t.name.split(".")[0] for t in TABLES}
    sql = "\n".join(m.sql for m in migrations)
    for schema in schemas:
        assert f"CREATE SCHEMA IF NOT EXISTS {schema};" in sql
    for name in TABLE_BY_NAME:
        assert f"CREATE TABLE {name} " in sql, name
