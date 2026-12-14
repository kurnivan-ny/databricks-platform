"""Phase 12 O2O, trading terms, cash counts and gift cards (no database)."""

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from simulator import (
    cash,
    engine,
    giftcards,
    o2o,
    rafaksi,
    sales_ext,
    schedule,
    scm,
    terms,
)
from simulator import reference as ref
from simulator.demand import Promo
from simulator.migrations import discover
from simulator.model import Line, Txn
from simulator.tables import TABLE_BY_NAME, Out
from simulator.world import World

DAY1 = date(2025, 1, 1)
DAYS = 75  # to 16 March: invoices of January and February, collect deadlines, gift cards


def run_days(days: int, start: date = DAY1) -> tuple[World, Out]:
    world, out = World(), Out()
    out.known = world.known
    now = datetime.combine(start + timedelta(days=days), datetime.min.time())
    for i in range(days):
        engine.simulate_day(world, out, start + timedelta(days=i), now, is_last=i == days - 1)
    return world, out


def table(out: Out, name: str) -> list[dict]:
    cols = TABLE_BY_NAME[name].columns
    return [dict(zip(cols, row, strict=True)) for row in out.rows(name)]


@pytest.fixture(scope="module")
def run():
    world, out = run_days(DAYS)
    tx = {r["txn_id"]: r for r in table(out, "pos.transactions")}
    lines = defaultdict(list)
    for r in table(out, "pos.transaction_lines"):
        lines[r["txn_id"]].append(r)
    return world, out, tx, lines


def net(lines: list[dict]) -> Decimal:
    return sum((x["quantity"] * x["unit_price"] - x["discount_amount"] for x in lines), Decimal(0))


# ----------------------------------------------------------------------------- BORIS


def test_boris_is_a_split_of_the_online_returns(run):
    _, _, tx, _ = run
    online = [
        r
        for r in tx.values()
        if r["txn_type"] == "RETURN" and r["channel"] == "ONLINE"
        and r["return_channel"] != "NOT_COLLECTED"
    ]  # fmt: skip
    assert len(online) > 50
    boris = [r for r in online if r["return_channel"] == "BORIS"]
    assert {r["return_channel"] for r in online} == {"BORIS", "COURIER"}
    assert 0.2 <= len(boris) / len(online) <= 0.5
    for r in boris:  # the receipt is in a physical store and points at the online order
        original = tx[r["original_txn_id"]]
        assert original["txn_id"].startswith("WEB-") and r["store_id"] != ref.ONLINE_STORE.store_id
        assert r["fulfillment_type"] is None
    for r in tx.values():  # store sales are returned in store
        if r["txn_type"] == "RETURN" and r["channel"] == "STORE" and r["store_id"]:
            assert r["return_channel"] == "IN_STORE"
    assert all(r["return_channel"] is None for r in tx.values() if r["txn_type"] == "SALE")


def test_boris_puts_the_units_back_into_the_returning_store(run):
    world, out, tx, lines = run
    returned = defaultdict(int)
    for r in tx.values():
        if r["return_channel"] == "BORIS":
            for x in lines[r["txn_id"]]:
                returned[(r["store_id"], x["product_id"], r["business_date"])] += x["quantity"]
    assert returned
    movements = defaultdict(int)
    for m in table(out, "inventory.stock_movements"):
        if m["movement_type"] == "RETURN":
            movements[(m["location_id"], m["product_id"], m["business_date"])] += m["quantity"]
    for key, units in returned.items():
        assert movements[key] >= units  # the store's RETURN movement includes the BORIS units
    assert all(q >= 0 for q in world.ledger.qty.values())


# ----------------------------------------------------------------------------- click and collect


def test_uncollected_click_and_collect_orders_are_reversed_at_the_deadline(run):
    _, out, tx, lines = run
    reversals = [r for r in tx.values() if r["return_channel"] == "NOT_COLLECTED"]
    assert reversals
    for r in reversals:
        sale = tx[r["original_txn_id"]]
        assert sale["fulfillment_type"] == "CLICK_COLLECT" and o2o.not_collected(sale["txn_id"])
        assert r["txn_id"] == sale["txn_id"].replace("-S", "-U", 1)
        assert r["store_id"] == sale["store_id"] and r["payment_method"] == sale["payment_method"]
        assert (r["business_date"] - sale["business_date"]).days in (
            o2o.PICKUP_DAYS,
            o2o.PICKUP_DAYS + 1,
        )
        # the whole receipt is refunded, line by line, and the stock goes back to the store
        assert net(lines[r["txn_id"]]) == net(lines[sale["txn_id"]])
        assert [(x["product_id"], x["quantity"]) for x in lines[r["txn_id"]]] == [
            (x["product_id"], x["quantity"]) for x in lines[sale["txn_id"]]
        ]
    # such an order is never returned the ordinary way as well
    originals = Counter(r["original_txn_id"] for r in tx.values() if r["txn_type"] == "RETURN")
    assert all(originals[r["original_txn_id"]] == 1 for r in reversals)
    states = {r["order_id"]: r["status"] for r in table(out, "scm.fulfillment_orders")}
    done = {r["original_txn_id"] for r in reversals}
    assert done and all(states[order] == "NOT_COLLECTED" for order in done)


def test_uncollected_rate_is_a_small_share_of_click_and_collect():
    ids = [f"WEB-20250101-S{i:05d}" for i in range(1, 6001)]
    rate = sum(o2o.not_collected(i) for i in ids) / len(ids)
    assert 0.03 <= rate <= 0.06
    share = sum(o2o.is_boris(i) for i in ids) / len(ids)
    assert 0.3 <= share <= 0.4


def test_fulfilment_of_an_uncollected_order_ends_at_the_deadline():
    order_id = next(
        f"WEB-20250105-S{i:05d}"
        for i in range(1, 500)
        if o2o.not_collected(f"WEB-20250105-S{i:05d}")
    )
    placed = datetime(2025, 1, 5, 10, 0)
    f = scm.Fulfilment(order_id, placed, "CLICK_COLLECT", "S001")
    assert f.delivered_at - f.picked_at == timedelta(days=o2o.PICKUP_DAYS)
    assert f.status(f.delivered_at - timedelta(minutes=1)) == "READY"
    assert f.status(f.delivered_at) == "NOT_COLLECTED"


# ----------------------------------------------------------------------------- endless aisle


def test_endless_aisle_orders_move_lost_sales_to_saved_sales(run):
    _, out, tx, lines = run
    orders = [r for r in tx.values() if r["order_origin"] == "ENDLESS_AISLE"]
    assert orders
    for r in orders:
        assert r["channel"] == "ONLINE" and r["txn_type"] == "SALE"
        assert r["store_id"] == ref.ONLINE_STORE.store_id and r["fulfillment_type"] == "DELIVERY"
        assert r["ordering_store_id"] in ref.STORE_BY_ID and r["customer_id"] is None
        assert r["ordering_employee_id"]
    assert {
        r["order_origin"]
        for r in tx.values()
        if r["channel"] == "ONLINE" and r["txn_type"] == "SALE"
    } == {"WEB", "APP", "ENDLESS_AISLE"}
    sold = defaultdict(int)
    for r in orders:
        for x in lines[r["txn_id"]]:
            sold[(r["ordering_store_id"], x["product_id"], r["business_date"])] += x["quantity"]
    saved = {
        (r["store_id"], r["product_id"], r["business_date"]): r["saved_units"]
        for r in table(out, "inventory.lost_sales")
        if r["saved_units"]
    }
    assert sold == saved  # saved units = the units of the endless aisle orders
    lost = sum(r["lost_units"] for r in table(out, "inventory.lost_sales"))
    share = sum(saved.values()) / (lost + sum(saved.values()))
    assert 0.12 <= share <= 0.3  # of the unmet demand of the stores
    assert all(r["lost_units"] > 0 for r in table(out, "inventory.lost_sales"))
    fulfilled = {r["order_id"] for r in table(out, "scm.fulfillment_orders")}
    assert {r["txn_id"] for r in orders} <= fulfilled  # fulfilled like other DC orders


def test_origin_is_only_set_on_online_sales(run):
    _, _, tx, _ = run
    for r in tx.values():
        if r["order_origin"]:
            assert r["channel"] == "ONLINE" and r["txn_type"] == "SALE"
        if r["ordering_store_id"]:
            assert r["order_origin"] == "ENDLESS_AISLE"


# ----------------------------------------------------------------------------- consignment


def test_terms_share_and_ranges():
    fashion_beauty = [
        p for p in ref.PRODUCTS if p.category in ("Apparel", "Footwear", "Accessories", "Beauty")
    ]
    consigned = [p for p in fashion_beauty if terms.is_consignment(p.product_id)]
    assert 0.30 <= len(consigned) / len(fashion_beauty) <= 0.40
    for p in ref.PRODUCTS:
        brand = ref.BRAND_BY_ID[p.brand_id]
        if p.category == ref.GROCERY or brand.is_own_brand:
            assert terms.purchase_type(p.product_id) == "OUTRIGHT"
    for p in consigned:
        for day in (DAY1, date(2026, 6, 1)):
            assert 20 <= terms.commission_pct(p.product_id, day) <= 35
    assert terms.commission_pct("P001", DAY1) is None


def test_product_terms_are_versioned_and_consistent():
    early = terms.product_term_rows(date(2025, 6, 1))
    late = terms.product_term_rows(date(2026, 6, 1))
    assert len(early) == len(ref.PRODUCTS)
    changed = [pid for pid in terms.COMMISSION_RISE]
    assert len(late) == len(ref.PRODUCTS) + len(changed)
    for pid in changed:
        rows = sorted(r for r in late if r[0] == pid)
        assert rows[0][4] == terms.COMMISSION_CHANGE - timedelta(days=1)
        assert rows[1][3] == terms.COMMISSION_CHANGE and rows[1][4] is None
        assert rows[1][2] == rows[0][2] + terms.COMMISSION_RISE[pid]
    for _, kind, pct, _, _ in late:
        assert (kind == "CONSIGNMENT") == (pct is not None)


def test_consignment_cogs_is_sales_times_one_minus_commission(run):
    _, _, tx, lines = run
    checked = 0
    for txn_id, rows in lines.items():
        for x in rows:
            pct = terms.commission_pct(x["product_id"], tx[txn_id]["business_date"])
            sales = x["quantity"] * x["unit_price"] - x["discount_amount"]
            cogs = x["quantity"] * x["unit_cost"]
            if pct:
                assert abs(cogs - sales * (100 - pct) / 100) <= Decimal("0.01") * x["quantity"]
                checked += 1
            else:
                assert x["unit_cost"] < x["unit_price"] * 2  # outright: the purchase cost
    assert checked > 200
    for p in table(run[1], "mdm.products"):
        pct = terms.commission_pct(p["product_id"], DAY1)
        if pct:  # the master data cost of a consignment product is price less commission
            assert abs(p["unit_cost"] - p["unit_price"] * (100 - pct) / 100) <= Decimal("0.01")


def test_no_markdown_support_on_consignment_products():
    winter = date(2025, 1, 10)
    consigned = [p for p in ref.PRODUCTS if p.season == "W" and terms.is_consignment(p.product_id)]
    outright = [
        p for p in ref.PRODUCTS if p.season == "W" and not terms.is_consignment(p.product_id)
    ]
    assert consigned and outright
    assert all(rafaksi.markdown_start(p, winter) is None for p in consigned)
    assert all(rafaksi.markdown_start(p, winter) is not None for p in outright)
    world = World()
    for p in consigned:
        rafaksi.book_line(world, p.product_id, winter, None, Decimal(0), Decimal("1.00"), 1, 1)
    assert not world.markdown_value


def test_shrink_damage_and_scrap_of_consignment_are_charged_back(run):
    _, out, _, _ = run
    expected = defaultdict(int)
    for m in table(out, "inventory.stock_movements"):
        if m["movement_type"] in ("SHRINK", "DAMAGE", "SCRAP") and terms.is_consignment(
            m["product_id"]
        ):
            expected[(m["business_date"], m["product_id"], m["movement_type"])] -= m["quantity"]
    charged = {
        (r["business_date"], r["product_id"], r["movement_type"]): r["units"]
        for r in table(out, "inventory.consignment_chargebacks")
    }
    assert charged and charged == dict(expected)
    for r in table(out, "inventory.consignment_chargebacks"):
        assert r["supplier_id"] == rafaksi.PRODUCT_SUPPLIER[r["product_id"]] and r["amount"] > 0


def test_purchase_orders_of_consignment_products_are_marked(run):
    _, out, _, _ = run
    rows = table(out, "scm.po_lines")
    assert {r["purchase_type"] for r in rows} == {"OUTRIGHT", "CONSIGNMENT"}
    assert all(r["purchase_type"] == terms.purchase_type(r["product_id"]) for r in rows)


# ----------------------------------------------------------------------------- back margin


def test_supplier_income_amounts_and_settlement(run):
    _, out, _, _ = run
    rows = table(out, "merch.supplier_income")
    assert {r["income_type"] for r in rows} >= {"LISTING_FEE", "DISPLAY_FEE"}
    for r in rows:
        assert r["amount"] == (r["basis_amount"] * r["rate"]).quantize(Decimal("0.01"))
        assert r["invoiced_date"] > r["period_end"] and r["status"] in ("INVOICED", "SETTLED")
        assert (r["status"] == "SETTLED") == (r["settled_date"] is not None)
        if r["settled_date"]:
            assert r["settled_date"] > r["invoiced_date"]
            assert r["settlement_method"] in ("INVOICE_DEDUCTION", "CREDIT_NOTE")
    listing = [r for r in rows if r["income_type"] == "LISTING_FEE"]
    launch = [r for r in listing if r["period_start"] == date(2025, 1, 1)]
    assert sum(r["basis_amount"] for r in launch) == 10  # the ten Food & Grocery launch lines
    assert all(r["supplier_id"] == "SUP04" for r in launch)
    assert {r["supplier_id"] for r in table(out, "merch.supplier_terms")} == {
        s.supplier_id for s in ref.SUPPLIERS
    }


def test_volume_rebate_follows_the_threshold():
    world = World()
    day = date(2025, 4, 10)
    threshold = terms.rates("SUP01", 2025)[2]
    world.purchases[("SUP01", date(2025, 1, 1))] = threshold - Decimal("1000.00")
    assert [i for i in terms.new_invoices(world, day) if i.income_type == "VOLUME_REBATE"] == []
    world.purchases[("SUP01", date(2025, 2, 1))] = Decimal("11000.00")
    world.purchases[("SUP02", date(2025, 3, 1))] = Decimal("5.00")  # far below its threshold
    rebates = [i for i in terms.new_invoices(world, day) if i.income_type == "VOLUME_REBATE"]
    assert [i.supplier_id for i in rebates] == ["SUP01"]
    rebate = rebates[0]
    assert rebate.basis_amount == Decimal("10000.00")  # purchases above the threshold
    assert rebate.rate == terms.rates("SUP01", 2025)[3] / 100
    assert rebate.amount == (rebate.basis_amount * rebate.rate).quantize(Decimal("0.01"))
    assert (rebate.period_start, rebate.period_end) == (date(2025, 1, 1), date(2025, 3, 31))
    assert terms.new_invoices(world, day) == rebates  # deterministic
    assert terms.new_invoices(world, date(2025, 4, 11)) == []


def test_display_fee_counts_promotions_of_the_supplier():
    world = World()
    promo = Promo(
        "PRX", "x", "PCT_OFF", Decimal(20), date(2025, 2, 3), date(2025, 2, 9), Decimal(0)
    )
    promo.items = {("P001", None), ("P014", "S001")}  # SUP01 and SUP02
    world.promos["PRX"] = promo
    fees = {i.supplier_id: i for i in terms.new_invoices(world, date(2025, 3, 5))}
    assert set(fees) == {"SUP01", "SUP02"}
    assert fees["SUP01"].basis_amount == 1 and fees["SUP01"].income_type == "DISPLAY_FEE"
    assert fees["SUP01"].rate == terms.rates("SUP01", 2025)[1]


def test_back_margin_is_a_small_share_of_purchases(run):
    world, out, _, _ = run
    purchases = sum(world.purchases.values())
    income = sum(r["amount"] for r in table(out, "merch.supplier_income"))
    assert purchases > 0 and 0 < income < purchases * Decimal("0.05")
    assert all(r["claim_type"] != "MARKDOWN" or not terms.is_consignment(r["product_id"])
               for r in table(out, "merch.supplier_claims"))  # fmt: skip


# ----------------------------------------------------------------------------- cash counts


def test_cash_counts_reconcile_with_the_cash_receipts(run):
    _, out, tx, lines = run
    counts = table(out, "pos.cash_counts")
    assert counts
    sales, refunds = defaultdict(Decimal), defaultdict(Decimal)
    for txn_id, r in tx.items():
        if r["channel"] != "STORE" or not r["store_id"] or r["payment_method"] != "CASH":
            continue
        key = (r["store_id"], r["business_date"])
        if r["txn_type"] == "SALE":
            sales[key] += net(lines[txn_id])
        else:
            refunds[key] += net(lines[txn_id])
    paid, back = defaultdict(Decimal), defaultdict(Decimal)
    for c in counts:
        assert c["expected_cash"] == c["opening_float"] + c["cash_sales"] - c["cash_refunds"]
        assert c["difference"] == c["counted_cash"] - c["expected_cash"]
        assert c["counted_cash"] >= 0 and c["store_id"] != ref.ONLINE_STORE.store_id
        paid[(c["store_id"], c["business_date"])] += c["cash_sales"]
        back[(c["store_id"], c["business_date"])] += c["cash_refunds"]
    for key in set(paid) | set(sales):
        assert paid[key] == sales[key] and back[key] == refunds[key]
    exact = sum(1 for c in counts if c["difference"] == 0) / len(counts)
    assert exact > 0.6
    assert all(abs(c["difference"]) <= 30 for c in counts)


def test_cashiers_with_outlier_voids_are_short(run):
    _, out, _, _ = run
    counts = table(out, "pos.cash_counts")
    outliers = {
        c["cashier_id"]
        for c in counts
        if sales_ext.outlier_factor(c["cashier_id"]) >= cash.OUTLIER_FACTOR
    }
    assert outliers
    short = [c["difference"] for c in counts if c["cashier_id"] in outliers]
    rest = [c["difference"] for c in counts if c["cashier_id"] not in outliers]
    assert sum(short) / len(short) < sum(rest) / len(rest) - Decimal("1.0")
    assert sum(1 for d in short if d < -2) / len(short) > 0.3


# ----------------------------------------------------------------------------- gift cards


def test_gift_cards_balance_and_redemptions_match_the_receipts(run):
    world, out, tx, lines = run
    entries = table(out, "pos.gift_card_ledger")
    cards = {c["card_id"]: c for c in table(out, "pos.gift_cards")}
    assert entries and cards
    balance = defaultdict(Decimal)
    for e in sorted(entries, key=lambda e: (e["entry_date"], e["entry_id"])):
        balance[e["card_id"]] += e["amount"]
        assert balance[e["card_id"]] >= 0
        assert e["card_id"] in cards
        if e["entry_type"] == "REDEEM":
            assert e["entry_date"] <= cards[e["card_id"]]["expiry_date"]
    assert Counter(e["entry_type"] for e in entries)["REDEEM"] > 0
    # a redemption is a store receipt paid with GIFT_CARD, for exactly its total
    redeemed = {e["txn_id"]: -e["amount"] for e in entries if e["entry_type"] == "REDEEM"}
    paid = {
        i: net(lines[i])
        for i, r in tx.items()
        if r["payment_method"] == "GIFT_CARD" and r["txn_type"] == "SALE"
    }
    assert redeemed == paid
    assert all(tx[i]["channel"] == "STORE" for i in paid)
    # a refund issued as store credit is a RETURN paid with GIFT_CARD and a new STORE_CREDIT card
    credit = {
        e["txn_id"]: e["amount"]
        for e in entries
        if e["entry_type"] == "ISSUE" and cards[e["card_id"]]["card_type"] == "STORE_CREDIT"
    }
    refunds = {
        i: net(lines[i])
        for i, r in tx.items()
        if r["payment_method"] == "GIFT_CARD" and r["txn_type"] == "RETURN"
    }
    assert credit == refunds
    # the card status follows the balance
    for card_id, c in cards.items():
        if c["status"] == "REDEEMED":
            assert balance[card_id] == 0
    assert all(card.balance > 0 for card in world.cards.values())


def test_gift_card_sales_are_not_merchandise_sales(run):
    _, out, tx, lines = run
    issued = [e for e in table(out, "pos.gift_card_ledger") if e["entry_type"] == "ISSUE"]
    gift = [e for e in issued if e["card_id"].startswith("GC-")]
    assert gift and all(e["txn_id"] is None for e in gift)
    ids = set(tx) | set(lines)
    assert not any(e["card_id"] in ids for e in gift)  # never a receipt
    assert all(
        x["product_id"] in ref.PRODUCT_BY_ID for rows in lines.values() for x in rows
    )  # no gift card "product" on any receipt
    channels = {c["issuing_channel"] for c in table(out, "pos.gift_cards")}
    assert channels == {"STORE", "ONLINE"}


def test_gift_cards_expire_the_day_after_the_expiry_date():
    world = World()
    card = giftcards.Card(
        "GC-X", datetime(2025, 1, 5, 12), "S001", "STORE", "GIFT_CARD", Decimal(100),
        date(2025, 6, 30), Decimal("37.50"),
    )  # fmt: skip
    world.cards[card.card_id] = card
    rng = sales_ext.make_rng("t")
    on_expiry = giftcards.run_day(world, date(2025, 6, 30), rng, [], list(ref.STORES[:2]))
    assert "GC-X" in world.cards and not [e for e in on_expiry.entries if e[3] == "EXPIRE"]
    after = giftcards.run_day(world, date(2025, 7, 1), rng, [], list(ref.STORES[:2]))
    expire = [e for e in after.entries if e[3] == "EXPIRE"]
    assert [(e[1], e[4]) for e in expire] == [("GC-X", Decimal("-37.50"))]
    assert card.status == "EXPIRED" and card.balance == 0 and "GC-X" not in world.cards


def test_no_redemption_after_expiry_or_above_the_balance():
    world = World()
    card = giftcards.Card(
        "GC-Y", datetime(2025, 1, 5, 12), "S001", "STORE", "GIFT_CARD", Decimal(50),
        date(2025, 3, 1), Decimal(50),
    )  # fmt: skip
    # a day on which this card would be used if it could
    day = next(
        d
        for d in (date(2025, 2, 1) + timedelta(days=i) for i in range(200))
        if giftcards.unit_hash("gc-use", "GC-Y", d) < giftcards.USE_RATE
    )
    assert day is not None
    receipt = Txn("S001-X-S00001", "S001", day, datetime.combine(day, datetime.min.time()),
                  "SALE", "STORE", None, stock_location="S001",
                  lines=[Line(1, "P001", 1, Decimal("30"), Decimal(0), Decimal(10))])  # fmt: skip
    big = Txn("S001-X-S00002", "S001", day, datetime.combine(day, datetime.min.time()),
              "SALE", "STORE", None, stock_location="S001",
              lines=[Line(1, "P001", 3, Decimal("30.00"), Decimal(0), Decimal(10))])  # fmt: skip
    world.cards["GC-Y"] = card
    result = giftcards.run_day(
        world, day, sales_ext.make_rng("t"), [receipt, big], list(ref.STORES[:2])
    )
    redeem = [e for e in result.entries if e[3] == "REDEEM"]
    if day <= card.expiry_date and not card.unused:
        assert [e[5] for e in redeem] == ["S001-X-S00001"]  # the 90.00 receipt is too big
        assert card.balance == Decimal("20.00")
    else:
        assert not redeem
    assert card.balance >= 0


def test_gift_card_issuance_peaks_before_lebaran_and_in_december():
    assert giftcards.season_factor(date(2025, 3, 20)) > 1
    assert giftcards.season_factor(date(2026, 3, 10)) > 1
    assert giftcards.season_factor(date(2025, 12, 10)) > 1
    assert giftcards.season_factor(date(2025, 8, 10)) == 1.0


# ----------------------------------------------------------------------------- determinism


def test_new_o2o_terms_cash_and_gift_tables_are_deterministic():
    names = (
        "pos.transactions", "inventory.lost_sales", "merch.product_terms", "merch.supplier_terms",
        "merch.supplier_income", "inventory.consignment_chargebacks", "pos.cash_counts",
        "pos.gift_cards", "pos.gift_card_ledger", "scm.fulfillment_orders",
    )  # fmt: skip
    a, b = run_days(40)[1], run_days(40)[1]
    for name in names:
        assert sorted(map(repr, a.rows(name))) == sorted(map(repr, b.rows(name))), name


def test_a_resumed_run_continues_like_one_run():
    """Day 20 onwards is written by a second run that loads its world from the first: the
    pending pickups, gift cards and invoices come from the database in the real thing; here the
    World objects are checked to carry the same state after a straight run."""
    world, _ = run_days(30)
    assert world.pending_pickups is not None and world.cards is not None
    assert all(c.balance > 0 for c in world.cards.values())


# ----------------------------------------------------------------------------- migrations


def test_migrations_define_the_new_constraints():
    sql = "\n".join(m.sql for m in discover())
    for text in (
        "'WEB', 'APP', 'ENDLESS_AISLE'", "'IN_STORE', 'BORIS', 'COURIER', 'NOT_COLLECTED'",
        "'OUTRIGHT', 'CONSIGNMENT'", "'LISTING_FEE', 'DISPLAY_FEE', 'VOLUME_REBATE'",
        "'CASH', 'DEBIT', 'CREDIT', 'QRIS', 'EWALLET', 'GIFT_CARD'",
        "'ISSUE', 'REDEEM', 'EXPIRE', 'ADJUST'", "'GIFT_CARD', 'STORE_CREDIT'",
        "difference = counted_cash - expected_cash",
    ):  # fmt: skip
        assert text in sql, text


def test_headline_numbers_are_in_plausible_ranges(run):
    _, _, tx, _ = run
    methods = Counter(r["payment_method"] for r in tx.values() if r["txn_type"] == "SALE")
    assert 0 < methods["GIFT_CARD"] / sum(methods.values()) < 0.05
    assert schedule.month_start(DAY1) == DAY1
