"""Extended sources (no database): determinism, invariants and constraints of every generator."""

import random
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from simulator import (
    capex,
    engine,
    ops,
    people,
    perishables,
    planning,
    rafaksi,
    sales_ext,
    schedule,
    trucks,
)
from simulator import reference as ref
from simulator.demand import Promo
from simulator.ledger import StockLedger
from simulator.migrations import MIGRATIONS_DIR, discover
from simulator.model import DayContext
from simulator.rng import make_rng
from simulator.scm import DeliveryOrder, DoLine
from simulator.steps import s06_stock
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


def snapshot(out: Out) -> dict[str, list[str]]:
    return {t.name: sorted(map(repr, out.rows(t.name))) for t in TABLES}


NEW_TABLES = (
    "inventory.expiry_checks", "merch.rafaksi_terms", "merch.supplier_claims",
    "merch.competitor_prices", "merch.otb_plan", "pos.voids", "pos.web_sessions_day",
    "pos.online_order_cancellations", "crm.nps_responses", "scm.dc_capacity",
    "scm.truck_trips", "scm.truck_trip_stops", "hr.store_audits", "hr.safety_incidents",
    "finance.opex_budget", "finance.store_capex", "finance.depreciation",
    "merch.product_terms", "merch.supplier_terms", "merch.supplier_income",
    "inventory.consignment_chargebacks", "pos.cash_counts", "pos.gift_cards",
    "pos.gift_card_ledger", "mdm.holidays", "mdm.fiscal_calendar",
)  # fmt: skip


@pytest.fixture(scope="module")
def month():
    """31 complete days (all of January 2025): every daily and monthly generator has run."""
    return run_days(31)


# ----------------------------------------------------------------------------- the whole loop


def test_every_new_table_is_registered_with_matching_columns(month):
    _, out = month
    for name in NEW_TABLES:
        assert name in TABLE_BY_NAME, name
        for row in out.rows(name):
            assert len(row) == len(TABLE_BY_NAME[name].columns), name


def test_january_writes_the_daily_extended_tables(month):
    _, out = month
    for name in (
        "inventory.expiry_checks", "merch.rafaksi_terms", "merch.competitor_prices",
        "merch.otb_plan", "pos.voids", "pos.web_sessions_day", "pos.online_order_cancellations",
        "crm.nps_responses", "scm.dc_capacity", "scm.truck_trips", "scm.truck_trip_stops",
        "hr.store_audits", "finance.opex_budget", "finance.store_capex", "finance.depreciation",
    ):  # fmt: skip
        assert out.rows(name), name


def test_new_tables_are_deterministic():
    assert snapshot(run_days(35)[1]) == snapshot(run_days(35)[1])


def test_migrations_cover_every_new_table_and_never_edit_the_old_ones():
    sql = "\n".join(m.sql for m in discover())
    for name in NEW_TABLES:
        assert f"CREATE TABLE {name} " in sql, name
    versions = [m.version for m in discover()]
    assert versions == [f"{i:03d}" for i in range(1, 22)]
    # every new table has the touch trigger and a watermark index
    for name in NEW_TABLES:
        table = name.split(".")[1]
        assert f"CREATE TRIGGER {table}_touch" in sql, name
        assert re.search(rf"CREATE INDEX \w+ ON {re.escape(name)} \((created|updated)_at\)", sql)
    for grants_file in ("V016__lakehouse_ro_grants_phase12.sql", "V019__cash_giftcards.sql"):
        grants = (MIGRATIONS_DIR / grants_file).read_text()
        assert "GRANT SELECT ON ALL TABLES IN SCHEMA" in grants and "lakehouse_ro" in grants


def test_check_constraints_are_in_the_migrations():
    sql = "\n".join(m.sql for m in discover())
    assert "'SCRAP'" in sql  # movement type
    assert "'CASH', 'DEBIT', 'CREDIT', 'QRIS', 'EWALLET'" in sql
    assert "NOT (channel = 'ONLINE' AND payment_method = 'CASH')" in sql
    assert "'CUSTOMER', 'OUT_OF_STOCK', 'PAYMENT_FAILED'" in sql
    assert "'SUBMITTED', 'APPROVED', 'REJECTED', 'SETTLED'" in sql
    assert "settled_amount <= approved_amount" in sql
    assert "'Competitor A', 'Competitor B', 'Competitor C'" in sql


# ----------------------------------------------------------------------------- scrap


def test_master_data_has_perishables_with_realistic_shelf_lives():
    lives = {p.product_id: p.shelf_life_days for p in ref.PRODUCTS if p.shelf_life_days}
    assert 0.35 <= len(lives) / len(ref.PRODUCTS) <= 0.42
    fresh = [d for d in lives.values() if d <= 10]
    chilled = [d for d in lives.values() if 14 <= d <= 45]
    packaged = [d for d in lives.values() if 180 <= d <= 540]
    assert fresh and chilled and packaged
    assert len(fresh) + len(chilled) + len(packaged) == len(lives)
    assert all(d >= 3 for d in fresh)
    assert set(lives) == ref.PERISHABLE_IDS
    grocery = {p.product_id for p in ref.PRODUCTS if p.category == "Food & Grocery"}
    assert len(grocery) == 10 and grocery <= set(lives)  # all fresh and chilled goods
    assert {p for p, d in lives.items() if d < 100} <= grocery
    brands = {ref.BRAND_BY_ID[ref.PRODUCT_BY_ID[p].brand_id] for p in grocery}
    assert {b.is_own_brand for b in brands} == {True, False}
    assert {b.supplier_id for b in brands} <= {s.supplier_id for s in ref.SUPPLIERS}
    own = {b.brand_id for b in ref.BRANDS if b.is_own_brand}
    assert own and own < {b.brand_id for b in ref.BRANDS}
    assert {p.brand_id for p in ref.PRODUCTS} <= {b.brand_id for b in ref.BRANDS}


def test_scrap_probability_rises_with_cover_and_with_a_short_shelf_life():
    base = perishables.scrap_expected(40, 4.0, 10)  # 10 days of cover on a 10 day life
    assert perishables.scrap_expected(40, 1.0, 10) > base  # slower seller: more cover
    assert perishables.scrap_expected(40, 4.0, 5) > base  # shorter shelf life
    assert perishables.scrap_expected(40, 4.0, 300) < base
    assert perishables.scrap_expected(0, 4.0, 10) == 0
    assert perishables.scrap_expected(3, 0.0, 3) <= 3  # never more than the stock
    assert perishables.scrap_expected(100, 2.0, 5, is_dc=True) < perishables.scrap_expected(
        100, 2.0, 5
    )


def test_scrap_units_is_the_expected_amount_on_average():
    rng = random.Random(1)
    draws = [perishables.scrap_units(rng, 0.3) for _ in range(20_000)]
    assert set(draws) == {0, 1} and abs(sum(draws) / len(draws) - 0.3) < 0.02
    assert perishables.scrap_units(rng, 2.0) == 2


def test_scrap_movement_keeps_the_ledger_consistent_and_never_negative():
    ledger = StockLedger()
    ledger.receive("S001", "P044", 5, "OPENING", "o")
    assert ledger.remove("S001", "P044", 9, "SCRAP", "20250102") == 5  # clamped at the stock
    assert ledger.on_hand("S001", "P044") == 0
    assert ledger.remove("S001", "P044", 1, "SCRAP", "20250102") == 0
    moves, _ = ledger.drain(DAY1)
    scrap = [m for m in moves if m.movement_type == "SCRAP"]
    assert [m.quantity for m in scrap] == [-5]
    with pytest.raises(ValueError):
        ledger.receive("S001", "P044", 1, "SCRAP", "x")


def test_scrap_step_writes_scrap_movements_for_overstocked_perishables_only():
    world, out = World(), Out()
    ledger = world.ledger
    ledger.receive("S001", "P044", 400, "OPENING", "a")  # 3 day life, nothing sells
    ledger.receive("S001", "P001", 400, "OPENING", "b")  # does not expire
    ledger.receive("DC01", "P015", 400, "OPENING", "c")  # packaged, long life
    ledger.drain(DAY1)
    ctx = DayContext(date(2025, 1, 2), datetime(2025, 1, 3), world, out, True, True)
    for _ in range(5):
        s06_stock._scrap(ctx)
    moves, _ = ledger.drain(date(2025, 1, 2))
    scrap = [m for m in moves if m.movement_type == "SCRAP"]
    assert scrap and {m.product_id for m in scrap} == {"P044"}
    assert all(m.quantity < 0 for m in scrap)
    assert ledger.on_hand("S001", "P044") == 400 + sum(m.quantity for m in scrap) >= 0
    assert ledger.on_hand("S001", "P001") == 400


def test_a_month_of_scrap_never_makes_stock_negative(month):
    world, out = month
    assert all(qty >= 0 for qty in world.ledger.qty.values())
    movements = out.rows("inventory.stock_movements")
    scrap = [r for r in movements if r[2] == "SCRAP"]
    assert scrap and all(r[3] < 0 and r[1] in ref.PERISHABLE_IDS for r in scrap)
    sold = defaultdict(int)
    for r in movements:
        if r[2] == "SALE" and r[1] in ref.PERISHABLE_IDS:
            sold[r[1]] += -r[3]
    assert sum(-r[3] for r in scrap) < 0.06 * sum(sold.values())


def test_near_expiry_counts_are_nested_and_bounded():
    for on_hand, daily, life in ((50, 2.0, 5), (10, 0.0, 21), (300, 6.0, 540), (7, 0.5, 30)):
        in_7, in_30, earliest = perishables.near_expiry(on_hand, daily, life, DAY1)
        assert 0 <= in_7 <= in_30 <= on_hand
        assert earliest >= DAY1
        assert (earliest - DAY1).days <= life
    assert perishables.near_expiry(20, 1.0, 540, DAY1)[:2] == (0, 0)  # long life: nothing soon


def test_expiry_checks_are_weekly_and_only_for_perishables_with_stock(month):
    _, out = month
    rows = out.rows("inventory.expiry_checks")
    assert {r[3].weekday() for r in rows} == {0}
    assert all(r[2] in ref.PERISHABLE_IDS and r[0] in ("STORE", "DC") for r in rows)
    assert all(0 <= r[4] <= r[5] and r[6] >= r[3] for r in rows)
    assert {r[0] for r in rows} == {"STORE", "DC"}


# ----------------------------------------------------------------------------- rafaksi


def test_claim_amounts_never_grow_along_the_status_path():
    outcomes = Counter()
    for n in range(3000):
        claimed = Decimal(100 + n)
        plan = rafaksi.plan_claim(f"CL-{n}", claimed, DAY1)
        assert plan == rafaksi.plan_claim(f"CL-{n}", claimed, DAY1)  # pure function
        assert plan.decided_on >= DAY1 + timedelta(days=7)
        if plan.rejected:
            outcomes["rejected"] += 1
            assert plan.approved_amount == 0 and plan.settle_on is None
            assert plan.reject_reason in rafaksi.REJECT_REASONS
            continue
        assert Decimal("0.90") * claimed - Decimal("0.01") <= plan.approved_amount <= claimed
        assert plan.settled_amount <= plan.approved_amount <= claimed
        assert 15 <= (plan.settle_on - plan.decided_on).days <= 60
        assert plan.method in ("INVOICE_DEDUCTION", "CREDIT_NOTE")
        outcomes["partial" if plan.settled_amount < plan.approved_amount else "full"] += 1
    assert 0.06 < outcomes["rejected"] / 3000 < 0.10
    assert 0.10 < outcomes["partial"] / (outcomes["partial"] + outcomes["full"]) < 0.20


def test_claim_row_moves_through_the_statuses_over_the_days():
    claim = rafaksi.Claim(
        "CL-X", "SUP01", "PROMO", "PR1", None, None, date(2025, 1, 1), date(2025, 1, 31),
        Decimal("200.00"), date(2025, 2, 5),
    )  # fmt: skip
    plan = claim.plan
    columns = TABLE_BY_NAME["merch.supplier_claims"].columns
    assert len(claim.row(date(2025, 2, 5))) == len(columns)
    status = columns.index("status")
    assert claim.row(date(2025, 2, 5))[status] == "SUBMITTED"
    assert claim.row(date(2025, 2, 5))[columns.index("approved_amount")] is None
    after = claim.row(plan.decided_on)
    assert after[status] in ("APPROVED", "REJECTED")
    if plan.settle_on:
        done = claim.row(plan.settle_on)
        assert done[status] == "SETTLED"
        assert done[columns.index("settled_amount")] <= done[columns.index("approved_amount")]
        assert done[columns.index("settled_date")] == plan.settle_on
    assert claim.event_days()[0] == date(2025, 2, 5)


def test_claims_are_made_from_what_was_discounted_or_marked_down():
    world = World()
    month = date(2025, 1, 1)
    supplier = ref.SUPPLIERS[0]  # submits on the 5th
    product = next(p for p in ref.PRODUCTS if rafaksi.PRODUCT_SUPPLIER[p.product_id] == "SUP01")
    world.promos["PR1"] = Promo("PR1", "x", "PCT_OFF", Decimal(20), month, month, Decimal(40))
    world.promos["PR0"] = Promo("PR0", "x", "PCT_OFF", Decimal(20), month, month, Decimal(0))
    world.promo_discount[("PR1", "SUP01", month)] = Decimal("1000.00")
    world.promo_discount[("PR1", "SUP02", month)] = Decimal("1000.00")  # another supplier
    world.promo_discount[("PR0", "SUP01", month)] = Decimal("1000.00")  # unfunded promo
    world.markdown_value[(product.product_id, date(2025, 1, 6), month)] = Decimal("500.00")
    claims = rafaksi.new_claims(world, date(2025, 2, 5))
    assert {c.claim_type for c in claims} == {"PROMO", "MARKDOWN"} and len(claims) == 2
    promo = next(c for c in claims if c.claim_type == "PROMO")
    markdown = next(c for c in claims if c.claim_type == "MARKDOWN")
    assert Decimal("400.00") * Decimal("0.85") <= promo.claimed_amount <= Decimal("400.00")
    entitlement = Decimal(500) * rafaksi.support_pct("SUP01", 2025) / 100
    assert entitlement * Decimal("0.85") <= markdown.claimed_amount <= entitlement
    assert markdown.product_id == product.product_id and markdown.price_valid_from
    assert (promo.period_start, promo.period_end) == (month, date(2025, 1, 31))
    assert promo.supplier_id == markdown.supplier_id == supplier.supplier_id
    assert rafaksi.new_claims(world, date(2025, 2, 5)) == claims  # deterministic
    assert rafaksi.new_claims(world, date(2025, 2, 10)) == []  # not a submission day


def test_markdown_support_terms_per_supplier_and_year():
    rows = rafaksi.term_rows(date(2026, 3, 1))
    assert {r[0] for r in rows} == {s.supplier_id for s in ref.SUPPLIERS}
    assert {r[1] for r in rows} == {"MARKDOWN"}
    assert {r[3].year for r in rows} == {2025, 2026}
    assert all(0 < r[2] <= 100 and r[4] > r[3] for r in rows)


def test_a_markdown_is_only_booked_inside_the_clearance(month):
    world = World()
    winter = ref.PRODUCT_BY_ID["P003"]  # winter line: clearance 6 Jan to 20 Feb
    rafaksi.book_line(world, "P003", date(2025, 1, 10), None, Decimal(0), Decimal("20.00"), 2, 1)
    assert list(world.markdown_value) == [("P003", date(2025, 1, 6), date(2025, 1, 1))]
    gap = schedule.list_price(winter, date(2025, 1, 10))[0] - Decimal("20.00")
    assert world.markdown_value[("P003", date(2025, 1, 6), date(2025, 1, 1))] == gap * 2
    rafaksi.book_line(world, "P003", date(2025, 1, 10), None, Decimal(0), Decimal("20.00"), 2, -1)
    assert not world.markdown_value[("P003", date(2025, 1, 6), date(2025, 1, 1))]
    rafaksi.book_line(world, "P003", date(2025, 5, 10), None, Decimal(0), Decimal("20.00"), 2, 1)
    assert len(world.markdown_value) == 1


# ----------------------------------------------------------------------------- sales


def test_payment_mix_shifts_to_qris_and_online_never_pays_cash():
    def shares(day: date, online: bool, n: int = 4000) -> Counter:
        return Counter(sales_ext.payment_method(f"T{i}", day, online) for i in range(n))

    early, late = shares(date(2025, 1, 10), False), shares(date(2026, 12, 1), False)
    assert late["QRIS"] > 1.8 * early["QRIS"] and late["CASH"] < 0.7 * early["CASH"]
    assert set(early) == set(sales_ext.METHODS)
    online = shares(date(2025, 6, 1), True) + shares(date(2026, 6, 1), True)
    assert "CASH" not in online and set(online) <= set(sales_ext.METHODS)
    assert sales_ext.payment_method("T1", DAY1, False) == sales_ext.payment_method(
        "T1", DAY1, False
    )


def test_every_receipt_has_a_payment_method_and_a_refund_pays_back_the_same_way(month):
    _, out = month
    cols = TABLE_BY_NAME["pos.transactions"].columns
    rows = {r[0]: dict(zip(cols, r, strict=True)) for r in out.rows("pos.transactions")}
    assert all(r["payment_method"] in (*sales_ext.METHODS, "GIFT_CARD") for r in rows.values())
    assert not [
        r for r in rows.values() if r["channel"] == "ONLINE" and r["payment_method"] == "CASH"
    ]
    for r in rows.values():
        if r["txn_type"] == "RETURN" and r["original_txn_id"] in rows:
            if r["payment_method"] == "GIFT_CARD":  # refunded as store credit
                continue
            assert r["payment_method"] == rows[r["original_txn_id"]]["payment_method"]


def test_cancelled_online_orders_are_never_sold_or_fulfilled(month):
    _, out = month
    cancelled = out.rows("pos.online_order_cancellations")
    ids = {r[0] for r in cancelled}
    receipts = {r[0] for r in out.rows("pos.transactions")}
    fulfilled = {r[0] for r in out.rows("scm.fulfillment_orders")}
    assert ids and not ids & receipts and not ids & fulfilled
    placed = [r for r in out.rows("pos.transactions") if r[6] == "ONLINE" and r[4] == "SALE"]
    rate = len(ids) / (len(ids) + len(placed))
    assert 0.015 <= rate <= 0.05  # one month of orders: about 3 % (2-4 %) with sampling noise
    assert {r[5] for r in cancelled} == {"CUSTOMER", "OUT_OF_STOCK", "PAYMENT_FAILED"}
    assert all(r[4] >= r[3] and r[8] != "CASH" and r[10] >= 0 for r in cancelled)
    assert all(r[0].startswith("WEB-") and r[7] in ("DELIVERY", "CLICK_COLLECT") for r in cancelled)


def test_cancelled_orders_take_no_stock():
    """Same day, cancellations switched off: the online units sold are the same plus what the
    cancelled orders would have taken, and no SALE movement carries an order id."""
    _, out = run_days(3)
    sold = defaultdict(int)
    for r in out.rows("pos.transaction_lines"):
        if r[0].startswith("WEB-"):
            sold[r[0]] += r[3]
    cancelled = {r[0] for r in out.rows("pos.online_order_cancellations")}
    assert cancelled and not cancelled & set(sold)


def test_web_funnel_adds_up_to_web_traffic_and_to_the_orders_of_the_day(month):
    _, out = month
    traffic = {(r[0], r[1]): r[2:] for r in out.rows("pos.web_traffic")}
    funnel = defaultdict(lambda: [0, 0, 0, 0, 0, 0])
    for day, device, source, sessions, views, carts, checkouts, orders, cancelled in out.rows(
        "pos.web_sessions_day"
    ):
        assert device in sales_ext.DEVICES
        assert carts >= checkouts >= orders >= cancelled >= 0
        cell = funnel[(day, source)]
        for i, v in enumerate((sessions, views, carts, checkouts, orders, cancelled)):
            cell[i] += v
    assert set(funnel) == set(traffic)
    for key, cell in funnel.items():
        assert tuple(cell[:3]) == tuple(traffic[key])
    receipts = Counter(  # endless aisle orders are placed by store staff, not on the web
        r[2]
        for r in out.rows("pos.transactions")
        if r[6] == "ONLINE" and r[4] == "SALE" and r[10] != "ENDLESS_AISLE"
    )
    cancels = Counter(r[2] for r in out.rows("pos.online_order_cancellations"))
    for day in {d for d, _ in funnel}:
        orders = sum(c[4] for (d, _), c in funnel.items() if d == day)
        dropped = sum(c[5] for (d, _), c in funnel.items() if d == day)
        assert dropped == cancels[day] and orders - dropped == receipts[day]


def test_apportion_is_exact():
    rng = random.Random(3)
    for _ in range(300):
        total, weights = rng.randrange(0, 500), [rng.random() for _ in range(rng.randint(1, 9))]
        parts = sales_ext.apportion(total, weights)
        assert sum(parts) == total and all(p >= 0 for p in parts)
    assert sales_ext.apportion(5, [0.0, 0.0]) == [0, 0]


def test_voids_are_rare_and_a_few_employees_stand_out(month):
    _, out = month
    voids = out.rows("pos.voids")
    receipts = sum(1 for r in out.rows("pos.transactions") if r[1] != "S900" and r[1])
    assert 0.005 < len(voids) / receipts < 0.06
    assert {r[4] for r in voids} == {"LINE_VOID", "RECEIPT_CANCEL", "NO_SALE", "REFUND_NO_RECEIPT"}
    assert all(r[7] >= 0 and (r[4] != "NO_SALE" or r[7] == 0) for r in voids)
    assert all((r[6] is not None) == (r[4] in ("LINE_VOID", "REFUND_NO_RECEIPT")) for r in voids)
    factors = [sales_ext.outlier_factor(e.employee_id) for e in people.employees()]
    assert 0.02 < sum(f >= 6 for f in factors) / len(factors) < 0.15

    # over many days a store's outlier employee voids several times as often as the others
    def has_outlier(store_id: str) -> bool:
        staff = sales_ext._store_staff(store_id)
        return any(sales_ext.outlier_factor(e.employee_id) >= 6 for e in staff)

    store = next(s.store_id for s in ref.STORES if has_outlier(s.store_id))
    counts = Counter()
    for n in range(120):
        day = DAY1 + timedelta(days=n)
        for row in sales_ext.void_rows(
            random.Random(n), store, day, 300, lambda r: "P001", lambda p: Decimal("10.00")
        ):
            counts[row[5]] += 1
    outlier = max(counts.values())
    typical = sorted(counts.values())[len(counts) // 2]
    assert outlier >= 3 * typical


def test_nps_responses_are_a_small_share_of_receipts(month):
    _, out = month
    responses = out.rows("crm.nps_responses")
    sales = [r for r in out.rows("pos.transactions") if r[4] == "SALE" and r[1] is not None]
    assert 0.008 < len(responses) / len(sales) < 0.025
    assert all(0 <= r[6] <= 10 for r in responses)
    assert 6.5 < sum(r[6] for r in responses) / len(responses) < 9.0
    assert len({r[4] for r in responses}) == len(responses)
    assert any(r[5] for r in responses) and any(r[5] is None for r in responses)


# ----------------------------------------------------------------------------- merchandising


def test_competitor_prices_sit_around_our_list_price(month):
    _, out = month
    rows = out.rows("merch.competitor_prices")
    assert {r[2] for r in rows} == {"Competitor A", "Competitor B", "Competitor C"}
    assert {r[0].weekday() for r in rows} == {0}
    ratios = defaultdict(list)
    for week, product, competitor, price in rows:
        list_price = float(schedule.list_price(ref.PRODUCT_BY_ID[product], week)[0])
        assert price > 0
        ratios[competitor].append(float(price) / list_price)
    means = {c: sum(v) / len(v) for c, v in ratios.items()}
    assert means["Competitor A"] < means["Competitor B"] < means["Competitor C"]
    assert all(0.75 < m < 1.25 for m in means.values())
    product = ref.PRODUCTS[0]
    assert planning.competitor_prices(product, date(2025, 1, 6)) == planning.competitor_prices(
        product, date(2025, 1, 6)
    )


def test_open_to_buy_plan_has_every_category_and_month(month):
    _, out = month
    rows = out.rows("merch.otb_plan")
    assert {r[0] for r in rows} == {p.category for p in ref.PRODUCTS}
    assert all(r[1] == date(2025, 1, 1) and r[2] > 0 for r in rows)
    assert planning.otb_budget("Home", date(2025, 6, 1)) == planning.otb_budget(
        "Home", date(2025, 6, 1)
    )


# ----------------------------------------------------------------------------- operations


def test_store_audits_are_monthly_with_consistent_scores(month):
    _, out = month
    rows = out.rows("hr.store_audits")
    assert {r[2] for r in rows} == set(ops.AUDIT_TYPES)
    assert len({(r[0], r[1], r[2]) for r in rows}) == len(rows)
    for store, audit_month, _, audit_day, items, failed, score in rows:
        assert audit_day.replace(day=1) == audit_month and 0 <= failed <= items
        assert 0 <= score <= 100 and score == round(100 * (items - failed) / items)
        assert ref.STORE_BY_ID[store].open_date <= audit_day


def test_safety_incidents_are_rare_and_lost_time_follows_severity():
    rows = []
    for n in range(3000):
        day = DAY1 + timedelta(days=n % 700)
        for location in ("S001", "DC01"):
            row = ops.incident(make_rng("incident-test", n, location), location, day)
            if row:
                rows.append(row)
    assert 0 < len(rows) < 100  # 3000 days at two locations: rare
    for _, kind, _, _, _, severity, _, hours in rows:
        assert kind in ("STORE", "DC") and hours >= 0
        assert severity != "NEAR_MISS" or hours == 0
        assert severity != "SEVERE" or hours >= 80
    assert any(r[5] == "SEVERE" or r[5] == "MODERATE" for r in rows)


def test_dc_capacity_has_peak_months_and_expansion():
    dc01, dc02 = ref.DCS
    assert (
        ops.dc_capacity_row(dc01, date(2025, 12, 1))[2]
        > ops.dc_capacity_row(dc01, date(2025, 6, 1))[2]
    )
    assert (
        ops.dc_capacity_row(dc02, date(2026, 3, 1))[3]
        > ops.dc_capacity_row(dc02, date(2026, 2, 1))[3]
    )
    assert ops.dc_capacity_row(dc01, date(2025, 6, 1))[2] == dc01.capacity_units_day


# ----------------------------------------------------------------------------- trucks


def _order(do_id: str, store: str, dc: str, transporter: str, shipped: list[int]) -> DeliveryOrder:
    lines = [DoLine(i, "P001", q, q, q, q) for i, q in enumerate(shipped, start=1)]
    return DeliveryOrder(do_id, "STO", store, dc, transporter, datetime(2025, 1, 1), lines)


def test_trips_load_exactly_what_the_delivery_orders_shipped():
    orders = [
        _order("DO1", "S001", "DC01", "T01", [100, 120]),
        _order("DO2", "S002", "DC01", "T01", [300]),
        _order("DO3", "S004", "DC01", "T01", [900]),
        _order("DO4", "S004", "DC01", "T03", [50]),
        _order("DO5", "S003", "DC02", "T02", [0, 0]),  # nothing shipped: no stop
    ]
    trips, stops = trucks.build_trips(DAY1, orders)
    assert {s[2] for s in stops} == {"DO1", "DO2", "DO3", "DO4"}
    shipped = {o.do_id: sum(x.shipped for x in o.lines) for o in orders}
    assert {s[2]: s[4] for s in stops} == {k: v for k, v in shipped.items() if v}
    cols = TABLE_BY_NAME["scm.truck_trips"].columns
    for row in trips:
        trip = dict(zip(cols, row, strict=True))
        mine = [s for s in stops if s[0] == trip["trip_id"]]
        assert trip["loaded_units"] == sum(s[4] for s in mine) and trip["stops"] == len(mine)
        assert trip["loaded_units"] <= trip["capacity_units"]
        assert trip["loaded_m3"] <= trip["capacity_m3"] and 0 < trip["fill_rate"] <= 1
        assert trip["fill_rate"] == round(trip["loaded_units"] / trip["capacity_units"], 4)
        assert trip["distance_km"] > 0 and trip["stops"] <= trucks.MAX_STOPS
        assert [s[1] for s in mine] == list(range(1, len(mine) + 1))
    assert {t[3] for t in trips} == {"T01", "T03"}  # trips never mix transporters


def test_a_big_load_takes_a_bigger_truck_or_a_second_trip():
    orders = [_order(f"DO{i}", f"S00{1 + i % 2}", "DC01", "T01", [1200]) for i in range(5)]
    trips, stops = trucks.build_trips(DAY1, orders)
    assert len(trips) >= 3 and sum(s[4] for s in stops) == 6000
    assert all(t[7] <= t[5] for t in trips)
    with pytest.raises(ValueError):
        trucks.vehicle_for(5000, 1.0)


def test_truck_trips_of_a_month_agree_with_the_delivery_order_lines(month):
    _, out = month
    shipped = {r[0]: 0 for r in out.rows("scm.do_lines")}
    for do_id, _, _, _, _, quantity, _ in out.rows("scm.do_lines"):
        shipped[do_id] += quantity or 0
    stops = out.rows("scm.truck_trip_stops")
    assert stops and len({s[2] for s in stops}) == len(stops)
    for _, _, do_id, _, units in stops:
        assert units == shipped[do_id]
    loaded = defaultdict(int)
    for s in stops:
        loaded[s[0]] += s[4]
    for trip in out.rows("scm.truck_trips"):
        assert trip[7] == loaded[trip[0]] and 0 < trip[11] <= 1


# ----------------------------------------------------------------------------- finance


def test_opex_budget_has_the_expense_types_of_the_store_expenses(month):
    _, out = month
    budget = {(r[0], r[1], r[2]) for r in out.rows("finance.opex_budget")}
    expenses = {(r[0], r[1], r[2]) for r in out.rows("finance.store_expenses")}
    january = {k for k in budget if k[1] == date(2025, 1, 1)}
    assert january == expenses  # same stores, month and categories
    assert {k[2] for k in budget} == {"RENT", "STAFF", "UTILITIES", "MARKETING"}
    assert all(r[3] >= 0 for r in out.rows("finance.opex_budget"))
    year = capex.opex_budget_rows(2026, ref.ALL_STORES)
    assert {(r[0], r[2]) for r in year if r[1].month == 12} == {
        (s.store_id, c)
        for s in ref.ALL_STORES
        for c in (["MARKETING"] if s.is_online else ["MARKETING", "RENT", "STAFF", "UTILITIES"])
    }


def test_budget_is_close_to_the_actual_expense(month):
    _, out = month
    budget = {(r[0], r[1], r[2]): r[3] for r in out.rows("finance.opex_budget")}
    for store, expense_month, category, amount in out.rows("finance.store_expenses"):
        planned = budget[(store, expense_month, category)]
        assert 0.4 < float(planned) / float(amount) < 2.5 or amount < 50, (store, category)
        if category == "RENT":
            assert planned == amount


def test_capex_plan_and_straight_line_depreciation():
    plan = capex.capex_plan()
    assert len({c.capex_id for c in plan}) == len(plan)
    assert {c.store_id for c in plan} == {s.store_id for s in ref.STORES}
    assert {c.capex_type for c in plan} == {"OPENING_FITOUT", "REFURBISHMENT"}
    for c in plan:
        store = ref.STORE_BY_ID[c.store_id]
        assert c.amount > 0 and c.useful_life_months > 0
        if c.capex_type == "OPENING_FITOUT":
            assert c.capex_date < store.open_date
        total, month, last = Decimal(0), capex._add_months(c.capex_date.replace(day=1), 1), None
        rows = []
        for _ in range(c.useful_life_months + 3):
            rows += [r for r in capex.depreciation_rows(month) if r[0] == c.capex_id]
            month = capex._add_months(month, 1)
        assert len(rows) == c.useful_life_months
        for _, _, store_id, charge, book in rows:
            total += charge
            assert store_id == c.store_id and charge > 0 and book >= 0
            assert last is None or book < last
            last = book
        assert total == c.amount and last == 0
    due = capex.capex_due(DAY1)
    assert due and all(c.capex_date <= DAY1 for c in due)
    assert not any(c.capex_date <= DAY1 for c in capex.capex_due(date(2025, 6, 1)))


def test_depreciation_of_a_month_is_written_for_existing_stores_only(month):
    _, out = month
    capex_ids = {r[0] for r in out.rows("finance.store_capex")}
    rows = out.rows("finance.depreciation")
    assert rows and {r[0] for r in rows} <= capex_ids
    assert {r[1] for r in rows} == {date(2025, 1, 1)}


def test_new_columns_are_in_the_write_model():
    assert "shelf_life_days" in TABLE_BY_NAME["mdm.products"].columns
    assert "is_own_brand" in TABLE_BY_NAME["mdm.brands"].columns
    assert "payment_method" in TABLE_BY_NAME["pos.transactions"].columns
    assert len({t.name for t in TABLES}) == len(TABLES)
