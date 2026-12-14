"""Fiscal calendar (``mdm.fiscal_calendar``): one row per date, 2025-01-01 .. 2027-12-31.

The fiscal year follows the calendar year and finance, budgets and opex budgets stay monthly by
calendar month (``fiscal_month`` = calendar month, ``fiscal_quarter`` = calendar quarter). On top
of that there is a retail week calendar:

* Weeks run Monday to Sunday (the same weeks as ``mdm.calendar.retail_week`` and the weekly
  forecast).
* **Week 1** is the week that contains 1 January when 1 January is a Monday, Tuesday, Wednesday
  or Thursday, otherwise the next week (ISO-like, keyed to the fiscal year). Weeks are never
  split, so the few days at the turn of the year that fall in the neighbouring year's week carry
  that week's ``fiscal_week_year`` (for example 2025-12-29 is in week 1 of week-year 2026, and
  2027-01-01 is in the last week of week-year 2026). ``fiscal_year`` is always the calendar year
  (finance, monthly), so group weeks by ``fiscal_week_year`` and months by ``fiscal_year``.
* A fiscal year has 52 or 53 weeks (``fiscal_year_weeks``, ``is_53_week_year``): the year
  from week 1 of this year up to week 1 of the next.
* **4-5-4**: the weeks of a fiscal year are grouped into 12 periods; each quarter has 4 + 5 + 4
  weeks (periods 1-3, 4-6, 7-9, 10-12), so a quarter is 13 weeks. In a 53-week year the extra
  week is appended to period 12 (5 weeks, so the fourth quarter has 14).
* ``comparable_date_ly`` is the same fiscal week and weekday of the previous fiscal year:
  364 days back, or 371 when the previous fiscal year had 53 weeks. Week 53 has no comparable
  date (NULL).
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import cache

FIRST_DATE, LAST_DATE = date(2025, 1, 1), date(2027, 12, 31)
PERIOD_WEEKS = (4, 5, 4) * 4  # weeks of periods 1..12


@cache
def week1_start(year: int) -> date:
    """Monday of fiscal week 1: the week of 1 January if that is Mon-Thu, else the next week."""
    jan1 = date(year, 1, 1)
    monday = jan1 - timedelta(days=jan1.weekday())
    return monday if jan1.weekday() <= 3 else monday + timedelta(days=7)


def year_weeks(year: int) -> int:
    return (week1_start(year + 1) - week1_start(year)).days // 7


def fiscal_year_of(day: date) -> int:
    for year in (day.year + 1, day.year, day.year - 1):
        if week1_start(year) <= day:
            return year
    raise ValueError(day)


def period_of_week(week: int, weeks_in_year: int) -> int:
    """Period 1-12 of a fiscal week; the 53rd week belongs to period 12."""
    end = 0
    for period, size in enumerate(PERIOD_WEEKS, start=1):
        end += size
        if week <= end:
            return period
    assert week <= weeks_in_year
    return 12


def row(day: date) -> tuple:
    year = fiscal_year_of(day)  # week-based year: weeks, 52/53, 4-5-4 and comparable_date_ly
    start = week1_start(year)
    week = (day - start).days // 7 + 1
    weeks = year_weeks(year)
    period = period_of_week(week, weeks)
    first_week = sum(PERIOD_WEEKS[: period - 1]) + 1
    last_week = (
        first_week + PERIOD_WEEKS[period - 1] - 1 + (1 if period == 12 and weeks == 53 else 0)
    )
    week_start = day - timedelta(days=day.weekday())
    ly = None if week == 53 else day - timedelta(days=7 * year_weeks(year - 1))
    return (
        day, day.year, (day.month - 1) // 3 + 1, day.month, week, week_start,
        week_start + timedelta(days=6), 7, weeks, weeks == 53, period, (period - 1) // 3 + 1,
        start + timedelta(days=7 * (first_week - 1)), start + timedelta(days=7 * last_week - 1),
        week - first_week + 1, ly, day.weekday() + 1, day.weekday() >= 5, year,
    )  # fmt: skip


COLUMNS = (
    "date fiscal_year fiscal_quarter fiscal_month fiscal_week fiscal_week_start fiscal_week_end "
    "days_in_fiscal_week fiscal_year_weeks is_53_week_year period_454 quarter_454 "
    "period_454_start period_454_end week_of_period_454 comparable_date_ly weekday is_weekend "
    "fiscal_week_year"
)


def rows() -> list[tuple]:
    days = (LAST_DATE - FIRST_DATE).days + 1
    return [row(FIRST_DATE + timedelta(days=i)) for i in range(days)]
