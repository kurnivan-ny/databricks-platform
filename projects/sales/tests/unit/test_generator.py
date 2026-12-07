from datetime import date, timedelta

from sales import generator
from sales.generator import (
    GeneratorConfig,
    date_range,
    generate_traffic,
    generate_transactions,
)
from sales.reference_data import PRODUCTS, STORES

DAY = date(2026, 6, 13)  # a Saturday
CONFIG = GeneratorConfig()


def build_day(day, config):
    """Traffic and receipts of every store for one day, as the simulator generates them."""
    traffic, transactions = [], []
    for store in STORES:
        record = generate_traffic(store, day, config)
        if record is None:
            continue
        traffic.append(record)
        transactions.extend(generate_transactions(store, day, record["visitors"], config))
    return {"traffic": traffic, "transactions": transactions}


def test_generation_is_deterministic():
    assert build_day(DAY, CONFIG) == build_day(DAY, CONFIG)
    assert build_day(DAY, GeneratorConfig(seed=7)) != build_day(DAY, CONFIG)


def test_stores_trade_only_after_opening():
    before = build_day(date(2026, 2, 28), CONFIG)["traffic"]
    after = build_day(date(2026, 3, 1), CONFIG)["traffic"]
    assert "S006" not in {r["store_id"] for r in before}
    assert "S006" in {r["store_id"] for r in after}


def test_transactions_are_consistent():
    files = build_day(DAY, CONFIG)
    traffic = {r["store_id"]: r["visitors"] for r in files["traffic"]}
    txns = files["transactions"]
    ids = [t["txn_id"] for t in txns]
    assert len(ids) == len(set(ids)), "transaction ids must be unique"

    sales = [t for t in txns if t["txn_type"] == "SALE" and t["store_id"]]
    for store_id, visitors in traffic.items():
        buyers = sum(1 for t in sales if t["store_id"] == store_id)
        assert 0.05 <= buyers / visitors <= 0.6

    sale_ids = {t["txn_id"] for t in sales}
    for ret in (t for t in txns if t["txn_type"] == "RETURN"):
        assert ret["original_txn_id"] in sale_ids
        assert len(ret["lines"]) == 1

    for txn in txns:
        for line in txn["lines"]:
            gross = round(line["unit_price"] * line["quantity"], 2)
            assert 0 <= line["discount_amount"] <= gross
            assert line["quantity"] > 0


def test_invalid_records_are_flagged_for_quarantine():
    txns = build_day(DAY, GeneratorConfig(bad_record_rate=0.05))["transactions"]
    invalid = [t for t in txns if t["store_id"] is None]
    assert invalid and all("-X" in t["txn_id"] for t in invalid)
    clean = build_day(DAY, GeneratorConfig(bad_record_rate=0.0))["transactions"]
    assert all(t["store_id"] for t in clean)


def test_seasonality_weekend_busier_than_weekday():
    store = STORES[0]
    assert generator.expected_traffic(store, date(2026, 6, 13)) > generator.expected_traffic(
        store, date(2026, 6, 9)
    )


def test_reference_records_hide_generator_knobs():
    store = STORES[0].to_record()
    assert set(store) == {
        "store_id",
        "store_name",
        "region",
        "city",
        "selling_area_m2",
        "open_date",
    }
    assert all(p.to_record()["unit_cost"] < p.to_record()["unit_price"] for p in PRODUCTS)


def test_date_range_is_inclusive():
    start = date(2026, 1, 1)
    assert date_range(start, start + timedelta(days=2))[-1] == date(2026, 1, 3)
    assert date_range(date(2026, 1, 2), date(2026, 1, 1)) == []
