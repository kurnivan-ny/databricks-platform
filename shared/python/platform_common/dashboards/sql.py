"""SQL helpers for dashboard datasets: query lines, parameters and formatting macros.

Scorecard tables cannot restyle NULL or show "+6.6 %" from a number, so YoY changes, money
and percentages are formatted as text in SQL. Write them as macros in a spec query:

    @yoy(net_sales_yoy)        -> "+6.6%" or "—"         AS net_sales_yoy
    @yoy_pts(p.margin_yoy_pts) -> "+0.3 pts" or "—"      AS margin_yoy_pts
    @money(budget)             -> "$1.2M", "$564.2K", "—" AS budget
    @pct(attainment)           -> "98.4%" or "—"          AS attainment

The alias is the expression's last name part (`p.x` -> `x`).
"""

from __future__ import annotations

import re
from typing import Any

from platform_common.dashboards.theme import DEFAULTS


def yoy_text(expr: str, alias: str, pts: bool = False) -> str:
    fmt = "'%+.1f pts'" if pts else "'%+.1f%%'"
    return (
        f"CASE WHEN {expr} IS NULL THEN '—' ELSE format_string({fmt}, "
        f"ROUND(CAST({expr} AS DOUBLE) * 100, 1) + 0.0) END AS {alias}"
    )


def money_text(expr: str, alias: str) -> str:
    return (
        f"CASE WHEN {expr} IS NULL THEN '—' "
        f"WHEN abs({expr}) >= 1000000 THEN "
        f"concat('$', format_number(CAST({expr} AS DOUBLE) / 1000000, 1), 'M') "
        f"ELSE concat('$', format_number(CAST({expr} AS DOUBLE) / 1000, 1), 'K') END AS {alias}"
    )


def pct_text(expr: str, alias: str) -> str:
    return (
        f"CASE WHEN {expr} IS NULL THEN '—' "
        f"ELSE format_string('%.1f%%', ROUND(CAST({expr} AS DOUBLE) * 100, 1) + 0.0) END AS {alias}"
    )


_MACROS = {
    "yoy": lambda e, a: yoy_text(e, a),
    "yoy_pts": lambda e, a: yoy_text(e, a, pts=True),
    "money": money_text,
    "pct": pct_text,
}
_MACRO = re.compile(r"@(yoy_pts|yoy|money|pct)\(([A-Za-z_][\w.]*)\)")


def expand_macros(sql: str) -> str:
    def replace(match: re.Match[str]) -> str:
        expr = match.group(2)
        return _MACROS[match.group(1)](expr, expr.rsplit(".", 1)[-1])

    return _MACRO.sub(replace, sql)


def query_lines(sql: str) -> list[str]:
    """Lakeview stores a query as lines that keep their newline."""
    return expand_macros(sql).splitlines(keepends=True)


def parameter(keyword: str) -> dict[str, Any]:
    """`period` is the month range of the global filter; anything else a multi-select."""
    if keyword == "period":
        return {
            "displayName": "period",
            "keyword": "period",
            "dataType": "DATE",
            "complexType": "RANGE",
            "defaultSelection": DEFAULTS["last_3_complete_months"],
        }
    return {
        "displayName": keyword,
        "keyword": keyword,
        "dataType": "STRING",
        "complexType": "MULTI",
        "defaultSelection": {"values": {"dataType": "STRING", "values": []}},
    }
