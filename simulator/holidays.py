"""Indonesian retail calendar (``mdm.holidays``) and the demand effects read from it.

The rows below are the single source of truth: the simulator writes them to ``mdm.holidays``
and every effect (store closures, Ramadan / Lebaran, THR, shopping events, school holidays)
is derived from the rows of that table, never from a second calendar. Islamic dates are the
published ones for 2025-2026 and approximate for 2027 (they may be off by a day).

Effects are multiplicative on the existing demand, deterministic, and normalised so the yearly
volume stays about the same (``store_factor`` and ``online_factor`` have a mean of 1 over
2025-2026, closed days included):

* Ramadan: store traffic +3 %, the THR weeks (14 to 7 days before Idul Fitri) +12 %, the last
  week +8 %; Food & Grocery up strongly (start, last 10 days), fashion sharply in the last
  two weeks (baju lebaran), beauty moderately, home a little.
* Idul Fitri days 1-2: stores closed; cuti bersama: 45 % of the traffic; then a post-Lebaran
  dip (85 %) for two weeks. Online keeps running (70 % / 85 % of the sessions).
* Payday (tanggal muda 25th-5th +7 %, tanggal tua 18th-24th -7 %).
* Online events 12.12 and 11.11 (sessions x3.2, conversion x1.3) and 9.9 (x2.2), a small store
  effect. December and Christmas Eve keep the existing seasonal uplift.
* Mid-year school holidays +5 % traffic; back-to-school lifts apparel and footwear.
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import cache
from typing import NamedTuple

from simulator import reference as ref

FIRST_YEAR, LAST_YEAR = 2025, 2027


class Holiday(NamedTuple):
    holiday_date: date
    holiday_code: str
    holiday_name: str
    holiday_type: str  # RELIGIOUS | NATIONAL | SHOPPING_EVENT | SCHOOL
    is_store_closed: bool
    reduced_hours: bool


# year -> {code: [(month, day), ...]}: dates that move with the lunar and religious calendars
_MOVABLE: dict[int, dict[str, list[tuple[int, int]]]] = {
    2025: {
        "RAMADAN_START": [(3, 1)], "IDUL_FITRI": [(3, 31), (4, 1)],
        "IDUL_FITRI_CUTI": [(3, 28), (4, 2), (4, 3), (4, 4), (4, 7)], "NYEPI": [(3, 29)],
        "GOOD_FRIDAY": [(4, 18)], "WAISAK": [(5, 12)], "ASCENSION": [(5, 29)],
        "IDUL_ADHA": [(6, 6)], "ISLAMIC_NEW_YEAR": [(6, 27)], "MAULID": [(9, 5)],
        "IMLEK": [(1, 29)], "CHRISTMAS_CUTI": [(12, 26)],
    },
    2026: {
        "RAMADAN_START": [(2, 18)], "IDUL_FITRI": [(3, 20), (3, 21)],
        "IDUL_FITRI_CUTI": [(3, 18), (3, 23), (3, 24)], "NYEPI": [(3, 19)],
        "GOOD_FRIDAY": [(4, 3)], "WAISAK": [(5, 31)], "ASCENSION": [(5, 14)],
        "IDUL_ADHA": [(5, 27)], "ISLAMIC_NEW_YEAR": [(6, 16)], "MAULID": [(8, 25)],
        "IMLEK": [(2, 17)],
    },
    2027: {
        "RAMADAN_START": [(2, 8)], "IDUL_FITRI": [(3, 10), (3, 11)],
        "IDUL_FITRI_CUTI": [(3, 8), (3, 12), (3, 15)], "NYEPI": [(3, 9)],
        "GOOD_FRIDAY": [(3, 26)], "WAISAK": [(5, 20)], "ASCENSION": [(5, 6)],
        "IDUL_ADHA": [(5, 16)], "ISLAMIC_NEW_YEAR": [(6, 6)], "MAULID": [(8, 14)],
        "IMLEK": [(2, 6)],
    },
}  # fmt: skip
# school holidays (inclusive month/day ranges) per year
_SCHOOL = {
    2025: {"SCHOOL_HOLIDAY": ((6, 28), (7, 12))},
    2026: {"SCHOOL_HOLIDAY": ((6, 27), (7, 12))},
    2027: {"SCHOOL_HOLIDAY": ((6, 26), (7, 11))},
}
BACK_TO_SCHOOL = ((7, 13), (7, 31))
YEAR_END_SCHOOL = ((12, 20), (12, 31))

# code -> (name, type, closed, reduced hours)
_META: dict[str, tuple[str, str, bool, bool]] = {
    "NEW_YEAR": ("New Year's Day", "NATIONAL", False, True),
    "IMLEK": ("Chinese New Year (Imlek)", "NATIONAL", False, False),
    "RAMADAN_START": ("Start of Ramadan", "RELIGIOUS", False, False),
    "NYEPI": ("Nyepi (Saka New Year)", "RELIGIOUS", False, True),
    "IDUL_FITRI": ("Idul Fitri (Lebaran)", "RELIGIOUS", True, False),
    "IDUL_FITRI_CUTI": ("Cuti bersama Idul Fitri", "RELIGIOUS", False, True),
    "GOOD_FRIDAY": ("Good Friday", "RELIGIOUS", False, False),
    "LABOUR_DAY": ("Labour Day", "NATIONAL", False, False),
    "WAISAK": ("Waisak", "RELIGIOUS", False, False),
    "ASCENSION": ("Ascension Day", "RELIGIOUS", False, False),
    "PANCASILA": ("Pancasila Day", "NATIONAL", False, False),
    "IDUL_ADHA": ("Idul Adha", "RELIGIOUS", False, True),
    "ISLAMIC_NEW_YEAR": ("Islamic New Year", "RELIGIOUS", False, False),
    "INDEPENDENCE_DAY": ("Independence Day (17 Agustus)", "NATIONAL", False, False),
    "MAULID": ("Maulid Nabi", "RELIGIOUS", False, False),
    "SHOP_99": ("9.9 online shopping day", "SHOPPING_EVENT", False, False),
    "SHOP_1111": ("11.11 online shopping day", "SHOPPING_EVENT", False, False),
    "SHOP_1212": ("Harbolnas 12.12", "SHOPPING_EVENT", False, False),
    "CHRISTMAS_EVE": ("Christmas Eve", "SHOPPING_EVENT", False, False),
    "CHRISTMAS": ("Natal (Christmas Day)", "RELIGIOUS", False, True),
    "CHRISTMAS_CUTI": ("Cuti bersama Natal", "RELIGIOUS", False, False),
    "NEW_YEARS_EVE": ("New Year's Eve", "SHOPPING_EVENT", False, False),
    "SCHOOL_HOLIDAY": ("School holiday (mid-year)", "SCHOOL", False, False),
    "BACK_TO_SCHOOL": ("Back to school", "SCHOOL", False, False),
    "SCHOOL_HOLIDAY_YEAR_END": ("School holiday (year end)", "SCHOOL", False, False),
}
_FIXED = (
    ("NEW_YEAR", 1, 1), ("LABOUR_DAY", 5, 1), ("PANCASILA", 6, 1), ("INDEPENDENCE_DAY", 8, 17),
    ("SHOP_99", 9, 9), ("SHOP_1111", 11, 11), ("SHOP_1212", 12, 12),
    ("CHRISTMAS_EVE", 12, 24), ("CHRISTMAS", 12, 25), ("NEW_YEARS_EVE", 12, 31),
)  # fmt: skip


def _row(day: date, code: str) -> Holiday:
    name, kind, closed, reduced = _META[code]
    return Holiday(day, code, name, kind, closed, reduced)


def _span(year: int, code: str, start: tuple[int, int], end: tuple[int, int]) -> list[Holiday]:
    first, last = date(year, *start), date(year, *end)
    return [_row(first + timedelta(days=i), code) for i in range((last - first).days + 1)]


def _build() -> tuple[Holiday, ...]:
    rows: list[Holiday] = []
    for year in range(FIRST_YEAR, LAST_YEAR + 1):
        rows += [_row(date(year, m, d), code) for code, m, d in _FIXED]
        for code, days in _MOVABLE[year].items():
            rows += [_row(date(year, m, d), code) for m, d in days]
        for code, (start, end) in _SCHOOL[year].items():
            rows += _span(year, code, start, end)
        rows += _span(year, "BACK_TO_SCHOOL", *BACK_TO_SCHOOL)
        rows += _span(year, "SCHOOL_HOLIDAY_YEAR_END", *YEAR_END_SCHOOL)
    return tuple(sorted(rows, key=lambda r: (r.holiday_date, r.holiday_code)))


ROWS: tuple[Holiday, ...] = _build()
BY_DATE: dict[date, tuple[Holiday, ...]] = {}
for _r in ROWS:
    BY_DATE[_r.holiday_date] = (*BY_DATE.get(_r.holiday_date, ()), _r)


def codes(day: date) -> frozenset[str]:
    return frozenset(r.holiday_code for r in BY_DATE.get(day, ()))


def closed(day: date) -> bool:
    """Stores are closed (``is_store_closed``): Idul Fitri days 1 and 2."""
    return any(r.is_store_closed for r in BY_DATE.get(day, ()))


def reduced_hours(day: date) -> bool:
    return any(r.reduced_hours for r in BY_DATE.get(day, ()))


def calendar_holiday(day: date) -> tuple[str, bool] | None:
    """(name, is public holiday) for ``mdm.calendar``: religious and national days only."""
    for r in BY_DATE.get(day, ()):
        if r.holiday_type in ("RELIGIOUS", "NATIONAL") and r.holiday_code != "RAMADAN_START":
            return r.holiday_name, True
    return None


@cache
def _anchor(year: int, code: str) -> date | None:
    days = [r.holiday_date for r in ROWS if r.holiday_date.year == year and r.holiday_code == code]
    return min(days) if days else None


def _offset(day: date) -> int | None:
    """Days since Idul Fitri day 1 of the year (negative before)."""
    fitri = _anchor(day.year, "IDUL_FITRI")
    return (day - fitri).days if fitri else None


def days_to_idul_fitri(day: date) -> int | None:
    """Days until Idul Fitri day 1 of the year (0 on the day, negative after)."""
    off = _offset(day)
    return None if off is None else -off


def _in_ramadan(day: date) -> bool:
    start, fitri = _anchor(day.year, "RAMADAN_START"), _anchor(day.year, "IDUL_FITRI")
    return bool(start and fitri and start <= day < fitri)


def _payday(day: date, up: float, down: float) -> float:
    if day.day >= 25 or day.day <= 5:
        return up  # tanggal muda
    if 18 <= day.day <= 24:
        return down  # tanggal tua
    return 1.0


def _store_raw(day: date) -> float:
    """Store traffic multiplier before normalising (0 on closed days)."""
    if closed(day):
        return 0.0
    here = codes(day)
    off = _offset(day)
    f = 1.0
    if "IDUL_FITRI_CUTI" in here:
        f = 0.45
    else:
        if _in_ramadan(day):
            f *= 1.03
        if off is not None:
            if -14 <= off <= -7:
                f *= 1.12  # THR: payday-like boost
            elif -6 <= off <= -1:
                f *= 1.08
            elif 3 <= off <= 16:
                f *= 0.85  # post-Lebaran dip
        if reduced_hours(day):
            f *= 0.55
        elif any(r.holiday_type == "NATIONAL" for r in BY_DATE.get(day, ())):
            f *= 1.05
    if "CHRISTMAS_EVE" in here:
        f *= 1.25
    if "NEW_YEARS_EVE" in here:
        f *= 1.10
    if here & {"SHOP_99", "SHOP_1111", "SHOP_1212"}:
        f *= 1.03
    if "SCHOOL_HOLIDAY" in here:
        f *= 1.05
    return f * _payday(day, 1.07, 0.93)


def _online_raw(day: date) -> float:
    here = codes(day)
    off = _offset(day)
    f = 1.0
    if here & {"SHOP_1111", "SHOP_1212"}:
        f *= 3.2
    elif "SHOP_99" in here:
        f *= 2.2
    if _in_ramadan(day):
        f *= 1.08
    if closed(day):
        f *= 0.7
    elif "IDUL_FITRI_CUTI" in here:
        f *= 0.85
    elif off is not None and 3 <= off <= 16:
        f *= 0.95
    return f * _payday(day, 1.04, 0.96)


@cache
def _norm(kind: str) -> float:
    """Mean of the raw factor over 2025-2026 (full years): effects average out to 1."""
    raw = _store_raw if kind == "store" else _online_raw
    first = date(FIRST_YEAR, 1, 1)
    days = [first + timedelta(days=i) for i in range(730)]
    return sum(raw(d) for d in days) / len(days)


@cache
def store_factor(day: date) -> float:
    return _store_raw(day) / _norm("store")


@cache
def online_factor(day: date) -> float:
    return _online_raw(day) / _norm("online")


def online_conversion(day: date) -> float:
    """Orders per session rise on the online shopping events."""
    return 1.3 if codes(day) & {"SHOP_99", "SHOP_1111", "SHOP_1212"} else 1.0


@cache
def category_factor(category: str, day: date) -> float:
    """Pick-weight multiplier of a category on a day (relative demand within the basket)."""
    off = _offset(day)
    here = codes(day)
    f = 1.0
    ramadan = _in_ramadan(day)
    start = _anchor(day.year, "RAMADAN_START")
    if category == ref.GROCERY:
        if ramadan:
            f *= 1.15
            if start and (day - start).days < 3:
                f *= 1.4  # stock-up at the start
            if off is not None and off >= -10:
                f *= 1.25  # the last 10 days
        if off is not None and -3 <= off <= -1:
            f *= 1.3
    elif category in ("Apparel", "Footwear", "Accessories"):
        if off is not None and -14 <= off <= -7:
            f *= 1.3
        elif off is not None and -6 <= off <= -1:
            f *= 1.8  # baju lebaran
        if "BACK_TO_SCHOOL" in here and category != "Accessories":
            f *= 1.15
    elif category == "Beauty":
        if off is not None and -14 <= off <= -1:
            f *= 1.25
    elif category == "Home" and off is not None and -7 <= off <= -1:
        f *= 1.15
    return f
