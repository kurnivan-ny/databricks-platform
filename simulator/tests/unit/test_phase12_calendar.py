"""Holiday calendar, seasonality effects and fiscal calendar (no database)."""

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

import pytest

from simulator import engine, fiscal, holidays, schedule, scm
from simulator import reference as ref
from simulator.tables import TABLE_BY_NAME, Out
from simulator.world import World

# ----------------------------------------------------------------------------- holiday rows


def test_holiday_rows_cover_three_years_with_unique_keys():
    rows = holidays.ROWS
    assert len(rows) == len({(r.holiday_date, r.holiday_code) for r in rows}) == 215
    assert min(r.holiday_date for r in rows) >= date(2025, 1, 1)
    assert max(r.holiday_date for r in rows) <= date(2027, 12, 31)
    assert {r.holiday_type for r in rows} == {"RELIGIOUS", "NATIONAL", "SHOPPING_EVENT", "SCHOOL"}
    by_code = defaultdict(list)
    for r in rows:
        by_code[r.holiday_code].append(r.holiday_date)
    assert by_code["IDUL_FITRI"] == [
        date(2025, 3, 31), date(2025, 4, 1), date(2026, 3, 20), date(2026, 3, 21),
        date(2027, 3, 10), date(2027, 3, 11),
    ]  # fmt: skip
    assert [d for d in by_code["IDUL_ADHA"]] == [
        date(2025, 6, 6),
        date(2026, 5, 27),
        date(2027, 5, 16),
    ]
    assert by_code["IMLEK"] == [date(2025, 1, 29), date(2026, 2, 17), date(2027, 2, 6)]
    assert len(by_code["SHOP_1212"]) == len(by_code["SHOP_1111"]) == len(by_code["SHOP_99"]) == 3
    # Ramadan starts 29-30 days before Idul Fitri day 1
    for start, fitri in zip(by_code["RAMADAN_START"], by_code["IDUL_FITRI"][::2], strict=True):
        assert 29 <= (fitri - start).days <= 30
    # only Idul Fitri days 1 and 2 close the stores; a row is never both closed and reduced
    assert {r.holiday_code for r in rows if r.is_store_closed} == {"IDUL_FITRI"}
    assert not [r for r in rows if r.is_store_closed and r.reduced_hours]
    assert any("2027-06" in str(d) for d in by_code["SCHOOL_HOLIDAY"])


def test_calendar_table_follows_the_holiday_table():
    assert schedule.calendar_row(date(2025, 3, 31))[1:3] == (True, "Idul Fitri (Lebaran)")
    assert schedule.calendar_row(date(2025, 12, 25))[1] is True
    assert schedule.calendar_row(date(2025, 12, 12))[1] is False  # a shopping event, not a holiday
    assert schedule.calendar_row(date(2025, 8, 12))[1] is False


# ----------------------------------------------------------------------------- effects


def test_effects_are_deterministic_and_normalised():
    days = [date(2025, 1, 1) + timedelta(days=i) for i in range(730)]
    assert [holidays.store_factor(d) for d in days] == [holidays.store_factor(d) for d in days]
    for kind in (holidays.store_factor, holidays.online_factor):
        for year in (2025, 2026):
            mean = sum(kind(d) for d in days if d.year == year) / 365
            assert 0.96 <= mean <= 1.04  # the yearly volume stays about the same


def test_lebaran_days_close_the_stores_and_online_keeps_running():
    store = ref.STORE_BY_ID["S001"]
    for day in (date(2025, 3, 31), date(2025, 4, 1), date(2026, 3, 20), date(2026, 3, 21)):
        assert holidays.closed(day) and not schedule.store_trading(store, day)
        assert schedule.traffic_mean(store, day) == 0
        assert holidays.online_factor(day) > 0.4  # online continues, a bit lower
    normal = date(2025, 5, 7)
    cuti = date(2025, 4, 2)  # cuti bersama: low traffic
    assert holidays.store_factor(cuti) < 0.5 * holidays.store_factor(normal)
    assert schedule.traffic_mean(store, cuti) > 0


def test_ramadan_thr_and_post_lebaran_shape():
    fitri = date(2025, 3, 31)
    thr = holidays.store_factor(fitri - timedelta(days=10))
    ramadan = holidays.store_factor(date(2025, 3, 12))
    after = holidays.store_factor(date(2025, 4, 14))
    plain = holidays.store_factor(date(2025, 5, 14))  # same weekday family, no event
    assert thr > ramadan > plain * 0.99
    assert after < plain  # post-Lebaran dip
    assert holidays.store_factor(date(2025, 4, 22)) > after  # recovered after two weeks


def test_category_effects_in_ramadan():
    fitri = date(2025, 3, 31)
    ordinary = date(2025, 8, 12)
    grocery = [holidays.category_factor(ref.GROCERY, fitri - timedelta(days=n)) for n in (1, 5, 28)]
    assert grocery[0] > 1.4 and grocery[1] > 1.3  # stock-up in the last 10 days
    assert holidays.category_factor(ref.GROCERY, date(2025, 3, 2)) > 1.4  # at the start
    assert holidays.category_factor(ref.GROCERY, ordinary) == 1.0
    assert holidays.category_factor("Apparel", fitri - timedelta(days=3)) >= 1.8  # baju lebaran
    assert holidays.category_factor("Apparel", fitri - timedelta(days=30)) == 1.0
    assert 1.2 < holidays.category_factor("Beauty", fitri - timedelta(days=5)) < 1.3
    assert holidays.category_factor("Apparel", date(2025, 7, 20)) > 1.1  # back to school
    assert holidays.category_factor("Footwear", date(2025, 7, 20)) > 1.1
    assert holidays.category_factor("Home", date(2025, 8, 12)) == 1.0


def test_online_shopping_events_spike_online_more_than_stores():
    normal = date(2025, 12, 9)  # a Tuesday just before
    event = date(2025, 12, 12)
    assert holidays.online_factor(event) > 2.5 * holidays.online_factor(normal)
    assert holidays.store_factor(event) < 1.3 * holidays.store_factor(normal)
    assert holidays.online_factor(date(2025, 11, 11)) > 2.5
    assert holidays.online_factor(date(2025, 9, 9)) / holidays.online_factor(date(2025, 9, 3)) > 1.8
    assert holidays.online_conversion(event) > 1.0 == holidays.online_conversion(normal)


def test_payday_window():
    low, mid, high = date(2025, 8, 21), date(2025, 8, 13), date(2025, 8, 27)  # no events
    assert holidays.store_factor(high) / holidays.store_factor(low) == pytest.approx(1.07 / 0.93)
    assert holidays.store_factor(low) < holidays.store_factor(mid) < holidays.store_factor(high)
    assert holidays.store_factor(date(2025, 8, 3)) > holidays.store_factor(mid)  # up to the 5th
    assert holidays.store_factor(date(2025, 8, 6)) == pytest.approx(holidays.store_factor(mid))


def test_yearly_volume_is_within_five_percent_of_the_old_model():
    """The old model had a handful of Western holiday factors; compare the yearly expected
    traffic and online sessions."""
    old = {(1, 1): 0.60, (5, 1): 1.10, (8, 15): 1.10, (12, 24): 1.25, (12, 25): 0.50,
           (12, 31): 1.10}  # fmt: skip
    for year in (2025, 2026):
        days = [date(year, 1, 1) + timedelta(days=i) for i in range(365)]
        before = sum(schedule.seasonality(d) * old.get((d.month, d.day), 1.0) for d in days)
        stores = sum(schedule.store_seasonality(d) for d in days)
        online = sum(schedule.online_seasonality(d) for d in days)
        assert 0.95 <= stores / before <= 1.05
        assert 0.95 <= online / before <= 1.05


# ----------------------------------------------------------------------------- simulation


def run_days(days: int, start: date) -> tuple[World, Out]:
    world, out = World(), Out()
    out.known = world.known
    now = datetime.combine(start + timedelta(days=days), datetime.min.time())
    for i in range(days):
        engine.simulate_day(world, out, start + timedelta(days=i), now, is_last=i == days - 1)
    return world, out


@pytest.fixture(scope="module")
def lebaran():
    return run_days(8, date(2025, 3, 28))  # cuti, Nyepi, Sunday, Idul Fitri 1 and 2, cuti, ...


def test_no_store_receipts_on_closed_days_but_online_keeps_working(lebaran):
    _, out = lebaran
    cols = TABLE_BY_NAME["pos.transactions"].columns
    rows = [dict(zip(cols, r, strict=True)) for r in out.rows("pos.transactions")]
    closed = {date(2025, 3, 31), date(2025, 4, 1)}
    on_closed = [r for r in rows if r["business_date"] in closed]
    assert on_closed  # online orders are still taken
    assert all(r["channel"] == "ONLINE" and r["store_id"] == "S900" for r in on_closed)
    assert not [r for r in on_closed if r["fulfillment_type"] == "CLICK_COLLECT"]
    assert Counter(r["business_date"] for r in rows if r["channel"] == "STORE")[date(2025, 4, 2)]
    traffic = {(r[0], r[1]): r[2] for r in out.rows("pos.store_traffic")}
    assert all(visitors == 0 for (_, day), visitors in traffic.items() if day in closed)
    assert any(day in closed for _, day in traffic)  # a row with 0 visitors, not a gap
    # no store shifts (the DCs keep working) and no cash counts on a closed day
    assert not [r for r in out.rows("hr.shifts") if r[3] in closed and r[2] in ref.STORE_BY_ID]
    assert not [r for r in out.rows("pos.cash_counts") if r[1] in closed]


def test_orders_placed_on_a_closed_day_are_picked_after_it():
    placed = datetime(2025, 3, 31, 10, 0)
    for suffix in range(20):
        f = scm.Fulfilment(f"WEB-20250331-S{suffix:05d}", placed, "DELIVERY", "DC01")
        assert f.picked_at >= datetime(2025, 4, 2, 9, 0) - timedelta(hours=0)
        assert f.promised_at == placed + timedelta(hours=24)  # the promise is missed
    ordinary = scm.Fulfilment("WEB-20250507-S00001", datetime(2025, 5, 7, 10), "DELIVERY", "DC01")
    assert ordinary.picked_at < datetime(2025, 5, 8, 12)


def test_the_new_calendar_tables_are_written_and_deterministic():
    a, b = run_days(3, date(2025, 3, 30))[1], run_days(3, date(2025, 3, 30))[1]
    assert len(a.rows("mdm.holidays")) == 215 and len(a.rows("mdm.fiscal_calendar")) == 1095
    for name in ("mdm.holidays", "mdm.fiscal_calendar", "pos.transactions", "pos.web_traffic"):
        assert sorted(map(repr, a.rows(name))) == sorted(map(repr, b.rows(name))), name
        for row in a.rows(name):
            assert len(row) == len(TABLE_BY_NAME[name].columns)


# ----------------------------------------------------------------------------- fiscal calendar


def test_week_one_rule():
    # 1 January on Monday..Thursday: week 1 is the week of 1 January
    assert fiscal.week1_start(2024) == date(2024, 1, 1)  # Monday
    assert fiscal.week1_start(2025) == date(2024, 12, 30)  # Wednesday
    assert fiscal.week1_start(2026) == date(2025, 12, 29)  # Thursday
    # Friday, Saturday, Sunday: the next week
    assert fiscal.week1_start(2027) == date(2027, 1, 4)  # Friday
    assert fiscal.week1_start(2022) == date(2022, 1, 3)  # Saturday
    assert fiscal.week1_start(2023) == date(2023, 1, 2)  # Sunday
    assert all(fiscal.week1_start(y).weekday() == 0 for y in range(2015, 2035))


def test_52_and_53_week_years():
    assert [fiscal.year_weeks(y) for y in (2025, 2026, 2027)] == [52, 53, 52]
    assert fiscal.year_weeks(2020) == 53 and fiscal.year_weeks(2021) == 52
    rows = {r[0]: r for r in fiscal.rows()}
    assert rows[date(2026, 12, 28)][4] == 53 and rows[date(2027, 1, 3)][4] == 53
    assert rows[date(2027, 1, 3)][18] == 2026  # the turn of the year belongs to the week's year
    assert rows[date(2027, 1, 3)][1] == 2027  # but the fiscal (finance) year is the calendar year
    assert (
        rows[date(2025, 12, 29)][18] == 2026
        and rows[date(2025, 12, 29)][1] == 2025
        and rows[date(2025, 12, 29)][4] == 1
    )
    assert rows[date(2026, 12, 28)][9] is True and rows[date(2025, 6, 1)][9] is False
    assert rows[date(2025, 1, 1)][4] == 1  # Wednesday: week 1 of 2025
    assert rows[date(2027, 1, 4)][4] == 1 and rows[date(2027, 1, 4)][18] == 2027


def test_454_periods_and_quarters():
    rows = fiscal.rows()
    assert len(rows) == 1095 and len({r[0] for r in rows}) == 1095
    for year in (2025, 2026, 2027):
        weeks = defaultdict(set)
        for r in rows:
            if r[18] == year:
                weeks[r[10]].add(r[4])  # period -> fiscal weeks
        size = {p: len(w) for p, w in weeks.items()}
        extra = 1 if fiscal.year_weeks(year) == 53 else 0
        assert size == {1: 4, 2: 5, 3: 4, 4: 4, 5: 5, 6: 4, 7: 4, 8: 5, 9: 4, 10: 4, 11: 5,
                        12: 4 + extra}  # fmt: skip
        quarters = Counter()
        for p, n in size.items():
            quarters[(p - 1) // 3 + 1] += n
        assert [quarters[q] for q in (1, 2, 3, 4)] == [13, 13, 13, 13 + extra]
    for r in rows:
        day, period_start, period_end, week_in_period = r[0], r[12], r[13], r[14]
        assert period_start.weekday() == 0 and period_end.weekday() == 6
        assert period_start <= day <= period_end
        assert r[5].weekday() == 0 and r[6] == r[5] + timedelta(days=6) and r[7] == 7
        assert (r[5] - period_start).days // 7 + 1 == week_in_period
        assert r[16] == day.weekday() + 1 and r[17] == (day.weekday() >= 5)
        assert r[3] == day.month and r[2] == (day.month - 1) // 3 + 1 and r[1] == day.year
    jan = fiscal.row(date(2025, 1, 27))  # first day of period 2 (weeks 5-9)
    assert (jan[10], jan[14], jan[12]) == (2, 1, date(2025, 1, 27))
    last = fiscal.row(date(2027, 1, 3))  # the 53rd week is in period 12
    assert last[10] == 12 and last[14] == 5 and last[13] == date(2027, 1, 3)


def test_comparable_date_ly_is_the_same_weekday_and_week():
    for r in fiscal.rows():
        day, week, ly = r[0], r[4], r[15]
        if week == 53:
            assert ly is None
            continue
        assert ly.weekday() == day.weekday()
        assert (day - ly).days in (364, 371)
        before = fiscal.row(ly)
        assert before[4] == week and before[18] == r[18] - 1
    assert (date(2026, 6, 10) - fiscal.row(date(2026, 6, 10))[15]).days == 364  # after 52 weeks
    assert (date(2027, 6, 9) - fiscal.row(date(2027, 6, 9))[15]).days == 371  # after a 53-week year
    assert fiscal.row(date(2027, 1, 4))[15] == date(2025, 12, 29)


def test_fiscal_weeks_match_the_retail_weeks_of_the_calendar():
    for r in fiscal.rows()[::17]:
        assert r[5] == schedule.retail_week(r[0])  # Monday weeks, like the weekly forecast
