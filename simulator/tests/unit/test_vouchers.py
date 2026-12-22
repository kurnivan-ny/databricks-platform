"""O2O vouchers (no database): issue, redeem across channels, expire, receipt consistency."""

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from simulator import engine, vouchers
from simulator.model import Line, Txn
from simulator.tables import TABLE_BY_NAME, Out
from simulator.world import World

DAY1 = date(2026, 6, 1)
DAYS = 60


def run_days(days: int, start: date = DAY1, now: datetime | None = None) -> tuple[World, Out]:
    world, out = World(), Out()
    out.known = world.known
    now = now or datetime.combine(start + timedelta(days=days), datetime.min.time())
    for i in range(days):
        engine.simulate_day(world, out, start + timedelta(days=i), now, is_last=i == days - 1)
    return world, out


def table(out: Out, name: str) -> list[dict]:
    cols = TABLE_BY_NAME[name].columns
    return [dict(zip(cols, row, strict=True)) for row in out.rows(name)]


@pytest.fixture(scope="module")
def run():
    world, out = run_days(DAYS)
    return world, out


def test_vouchers_are_issued_redeemed_and_expired(run):
    _, out = run
    rows = table(out, "crm.vouchers")
    assert 500 < len(rows) < 2000  # about 15 a day: small
    statuses = Counter(r["status"] for r in rows)
    assert all(statuses[s] > 20 for s in ("ACTIVE", "REDEEMED", "EXPIRED"))
    assert {r["issuing_channel"] for r in rows} == {"STORE", "ONLINE"}
    for r in rows:
        assert r["expiry_date"] > r["issue_date"]
        assert (r["voucher_type"] == "PERCENT") == (r["max_discount"] is not None)
        assert (r["issuing_channel"] == "ONLINE") == (r["issuing_store_id"] == "S900")
        assert r["campaign_id"] in vouchers.CAMPAIGNS


def test_redemptions_are_cross_channel_and_valid(run):
    _, out = run
    by_id = {r["voucher_id"]: r for r in table(out, "crm.vouchers")}
    redemptions = table(out, "crm.voucher_redemptions")
    assert len(redemptions) > 50
    cross = Counter(
        (by_id[r["voucher_id"]]["issuing_channel"], r["redemption_channel"]) for r in redemptions
    )
    assert cross[("ONLINE", "STORE")] > 0 and cross[("STORE", "ONLINE")] > 0
    assert cross[("STORE", "STORE")] > 0
    for r in redemptions:
        v = by_id[r["voucher_id"]]
        assert v["status"] == "REDEEMED"
        assert v["issue_date"] < r["business_date"] <= v["expiry_date"]  # not on the issue day
        assert r["discount_amount"] > 0
        if v["voucher_type"] == "FIXED":
            assert r["discount_amount"] <= v["discount_value"]
        else:
            assert r["discount_amount"] <= v["max_discount"]
    assert {v["status"] for v in by_id.values() if v["voucher_id"] not in {
        r["voucher_id"] for r in redemptions}} == {"ACTIVE", "EXPIRED"}  # fmt: skip


def test_the_receipt_carries_the_voucher_discount(run):
    """The redeemed amount is part of the discount of the member's receipt, which still adds up:
    net sales = sum of the lines, the discount never exceeds the gross, nothing for suppliers."""
    _, out = run
    vouchers_by_id = {r["voucher_id"]: r for r in table(out, "crm.vouchers")}
    txns = {r["txn_id"]: r for r in table(out, "pos.transactions")}
    lines = defaultdict(list)
    for r in table(out, "pos.transaction_lines"):
        lines[r["txn_id"]].append(r)
    for r in table(out, "crm.voucher_redemptions"):
        txn = txns[r["txn_id"]]
        assert txn["txn_type"] == "SALE" and txn["channel"] == r["redemption_channel"]
        assert txn["store_id"] == r["store_id"]
        assert txn["customer_id"] == vouchers_by_id[r["voucher_id"]]["customer_id"]
        extra = Decimal(0)
        for line in lines[r["txn_id"]]:
            gross = line["quantity"] * line["unit_price"]
            assert 0 <= line["discount_amount"] <= gross
            if line["promo_id"] is None:
                extra += line["discount_amount"]
        assert extra >= r["discount_amount"]  # promo-free lines carry at least the voucher
        net = sum(
            x["quantity"] * x["unit_price"] - x["discount_amount"] for x in lines[r["txn_id"]]
        )
        assert net >= vouchers_by_id[r["voucher_id"]]["min_spend"] - r["discount_amount"]
    redeemed = Counter(r["txn_id"] for r in table(out, "crm.voucher_redemptions"))
    assert max(redeemed.values()) == 1  # one voucher per receipt


def test_world_keeps_only_active_vouchers(run):
    world, out = run
    active = {r["voucher_id"] for r in table(out, "crm.vouchers") if r["status"] == "ACTIVE"}
    held = {v.voucher_id for h in world.vouchers.values() for v in h.values()}
    assert held == active


def test_a_partial_day_writes_only_what_has_happened():
    now = datetime(2026, 6, 10, 13, 0)
    _, out = run_days(10, now=now)
    for r in table(out, "crm.vouchers"):
        assert r["issued_at"] <= now
    for r in table(out, "crm.voucher_redemptions"):
        assert r["redeemed_at"] <= now
    done = {r["voucher_id"] for r in table(out, "crm.voucher_redemptions")}
    for r in table(out, "crm.vouchers"):
        assert (r["status"] == "REDEEMED") == (r["voucher_id"] in done)


def test_a_rerun_of_the_same_days_writes_the_same_rows():
    _, a = run_days(25)
    _, b = run_days(25)
    for name in ("crm.vouchers", "crm.voucher_redemptions", "pos.transaction_lines"):
        assert a.rows(name) == b.rows(name)


def test_amount_for_fixed_percent_and_cap():
    fixed = vouchers.new_voucher("STO-RECEIPT-3", "V1", "C1", "S001", datetime(2026, 6, 1, 10))
    pct = vouchers.new_voucher("ONL-APP-10", "V2", "C1", "S900", datetime(2026, 6, 1, 10))
    assert vouchers.amount_for(fixed, Decimal(50)) == 3
    assert vouchers.amount_for(fixed, Decimal(2)) == Decimal(2)  # never above the eligible net
    assert vouchers.amount_for(pct, Decimal("45.50")) == Decimal("4.55")
    assert vouchers.amount_for(pct, Decimal(400)) == Decimal(10)  # cap


def test_a_consignment_or_promo_line_is_not_discounted():
    from simulator import terms

    consignment = next(p for p in terms.CONSIGNMENT_START)
    txn = Txn("T1", "S001", DAY1, datetime(2026, 6, 1, 10), "SALE", "STORE", "C1")
    txn.lines = [
        Line(1, consignment, 1, Decimal(10), Decimal(0), Decimal(5)),
        Line(2, "P0001", 1, Decimal(10), Decimal(1), Decimal(5), "PROMO1"),
        Line(3, "P0002", 1, Decimal(10), Decimal(0), Decimal(5)),
    ]
    assert [x.line_no for x in vouchers._eligible(txn)] == [3]
