"""The Sales & Store Performance design: theme, colours, number formats, YoY text styles.

Every business dashboard uses these values, so the design is defined once.
"""

from __future__ import annotations

from typing import Any

BLUE = "#2563EB"
GREY = "#A3ADBB"
GREEN = "#00A972"
RED = "#E5484D"
AMBER = "#F2A600"
ORANGE = "#F47230"

COLOURS: dict[str, str] = {
    "blue": BLUE,
    "grey": GREY,
    "green": GREEN,
    "red": RED,
    "amber": AMBER,
    "orange": ORANGE,
}

UI_SETTINGS: dict[str, Any] = {
    "theme": {
        "canvasBackgroundColor": {"light": "#EEF2F7", "dark": "#0B1220"},
        "widgetBackgroundColor": {"light": "#FFFFFF", "dark": "#111A2E"},
        "widgetBorderColor": {"light": "#FFFFFF", "dark": "#111A2E"},
        "fontColor": {"light": "#0F172A", "dark": "#E2E8F0"},
        "selectionColor": {"light": "#2563EB", "dark": "#60A5FA"},
        "visualizationColors": [
            "#2563EB",
            "#F47230",
            "#00B894",
            "#F2A600",
            "#EE7FAC",
            "#008A17",
            "#6A4CE2",
            "#EC4647",
        ],
        "widgetHeaderAlignment": "LEFT",
        "fontFamily": "Inter",
        "widgetCornerRadius": 12,
    }
}

FORMATS: dict[str, dict[str, Any]] = {
    # $1.2M, $564.2K
    "usd": {
        "type": "number-currency",
        "currencyCode": "USD",
        "abbreviation": "compact",
        "decimalPlaces": {"type": "max", "places": 1},
    },
    # 12.3%
    "pct": {"type": "number-percent", "decimalPlaces": {"type": "max", "places": 1}},
    # 1.2K
    "num": {
        "type": "number-plain",
        "abbreviation": "compact",
        "decimalPlaces": {"type": "max", "places": 1},
    },
    # 2.35 (units per transaction)
    "num2": {
        "type": "number-plain",
        "abbreviation": "compact",
        "decimalPlaces": {"type": "max", "places": 2},
    },
    # 7.4
    "one": {"type": "number-plain", "decimalPlaces": {"type": "max", "places": 1}},
    # 1K, 950
    "int": {
        "type": "number-plain",
        "abbreviation": "compact",
        "decimalPlaces": {"type": "max", "places": 0},
    },
}


def _yoy_rules(negative: str, positive: str) -> dict[str, Any]:
    return {
        "type": "basic",
        "rules": [
            {
                "condition": {
                    "operand": {"type": "data-value", "value": "-"},
                    "operator": "startswith",
                },
                "foregroundColor": negative,
            },
            {
                "condition": {
                    "operand": {"type": "data-value", "value": "+"},
                    "operator": "startswith",
                },
                "foregroundColor": positive,
            },
        ],
    }


# Table cell colours for YoY text such as "+6.6%" / "-0.3 pts".
STYLES: dict[str, dict[str, Any]] = {
    "yoy": _yoy_rules(RED, GREEN),  # higher is better
    "yoy_inverted": _yoy_rules(GREEN, RED),  # lower is better (costs, stockouts)
}

# KPI card change colours: (above target, below target).
BETTER: dict[str, tuple[str, str]] = {
    "up": (GREEN, RED),
    "down": (RED, GREEN),
    "neutral": (BLUE, BLUE),
}

# Default selections of the global filters.
DEFAULTS: dict[str, dict[str, Any]] = {
    "last_3_complete_months": {
        "range": {"dataType": "DATE", "min": {"value": "now-3M/M"}, "max": {"value": "now-1M/M"}}
    },
    "closed_month": {"values": {"dataType": "STRING", "values": [{"value": "Closed month"}]}},
    # Forecast dashboard: accuracy of the 1-week-ahead forecast; the latest forecasting run.
    "one_week_ahead": {"values": {"dataType": "STRING", "values": [{"value": "+1 wk"}]}},
    "latest_run": {"values": {"dataType": "STRING", "values": [{"value": "Latest run"}]}},
}


def colour(name_or_hex: str) -> str:
    """`blue` -> `#2563EB`; a hex value passes through."""
    return COLOURS.get(name_or_hex, name_or_hex)


def number_format(name: str | None) -> dict[str, Any] | None:
    if name is None:
        return None
    try:
        return FORMATS[name]
    except KeyError:
        raise ValueError(f"unknown format {name!r}; use one of {sorted(FORMATS)}") from None


def table_style(name: str | None) -> dict[str, Any] | None:
    if name is None:
        return None
    try:
        return STYLES[name]
    except KeyError:
        raise ValueError(f"unknown style {name!r}; use one of {sorted(STYLES)}") from None
