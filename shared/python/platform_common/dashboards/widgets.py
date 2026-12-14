"""Widget builders in the Sales & Store Performance design.

Each function returns one Lakeview widget (without its grid position). `Field` pairs are
(field name, display name). Measures are read with MEASURE(); plain fields as columns.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from platform_common.dashboards.theme import (
    BETTER,
    BLUE,
    GREEN,
    GREY,
    RED,
    number_format,
    table_style,
)

Field = tuple[str, str]
Widget = dict[str, Any]

HEATMAP_RAMP = {"mode": "custom-sequential", "colors": {"start": "#DBEAFE", "end": "#1E40AF"}}
_HIDDEN_AXIS = {"hideTitle": True}


def _query(
    dataset: str,
    fields: Sequence[tuple[str, str]],
    disaggregated: bool = False,
    name: str = "main_query",
) -> dict[str, Any]:
    return {
        "name": name,
        "query": {
            "datasetName": dataset,
            "fields": [{"name": n, "expression": e} for n, e in fields],
            "disaggregated": disaggregated,
        },
    }


def _measure(name: str) -> tuple[str, str]:
    return (name, f"MEASURE(`{name}`)")


def _column(name: str) -> tuple[str, str]:
    return (name, f"`{name}`")


def _frame(title: str, description: str) -> dict[str, Any]:
    return {"showTitle": True, "title": title, "showDescription": True, "description": description}


def _month_axis(field: Field = ("month", "Month")) -> dict[str, Any]:
    return {
        "fieldName": field[0],
        "displayName": field[1],
        "scale": {"type": "temporal"},
        "axis": _HIDDEN_AXIS,
    }


def _categories(field: Field) -> dict[str, Any]:
    """Category axis sorted by value, largest first."""
    return {
        "fieldName": field[0],
        "displayName": field[1],
        "scale": {"type": "categorical", "sort": {"by": "x-reversed"}},
        "axis": _HIDDEN_AXIS,
    }


def text(name: str, markdown: str) -> Widget:
    """A markdown text box; the lines keep their newlines exactly as written."""
    return {"name": name, "multilineTextboxSpec": {"lines": markdown.splitlines(keepends=True)}}


REPOSITORY = "github.com/kurnivan-ny/databricks-platform"


def owner(name: str, project: str) -> Widget:
    """The About page's owner and support box."""
    return text(
        name,
        "### Owner & support\n"
        "\n"
        "- **Owner:** kurnivan-ny\n"
        f"- **Code, change history and issues:** [{REPOSITORY}](https://{REPOSITORY})"
        f" (`projects/{project}`)\n"
        "- **Questions or a number looks wrong?**"
        f" [Open a GitHub issue](https://{REPOSITORY}/issues/new)"
        " and include the page, the filters you used and a screenshot.\n",
    )


def freshness(name: str, schedule: str) -> Widget:
    """Hours since the gold table changed, shown as its timestamp (dataset `data_freshness`)."""
    return {
        "name": name,
        "queries": [
            _query(
                "data_freshness",
                [_column("hours_since_refresh"), _column("refreshed_label")],
                disaggregated=True,
            )
        ],
        "spec": {
            "version": 2,
            "widgetType": "counter",
            "encodings": {
                "value": {
                    "fieldName": "hours_since_refresh",
                    "displayName": "Last updated",
                    "format": number_format("one"),
                    "formatTemplate": "{{refreshed_label}}",
                }
            },
            "frame": _frame("Last updated", f"{schedule} · status on About"),
        },
    }


def kpi(
    name: str,
    dataset: str,
    measure: str,
    target: str,
    title: str,
    description: str,
    format: str,
    better: str = "up",
    target_label: str = "LY",
) -> Widget:
    """KPI card: value, target (last year by default) and the change %, coloured by `better`."""
    above, below = BETTER[better]
    fmt = number_format(format)
    return {
        "name": name,
        "queries": [_query(dataset, [_measure(measure), _measure(target)])],
        "spec": {
            "version": 2,
            "widgetType": "counter",
            "encodings": {
                "value": {"fieldName": measure, "displayName": title, "format": fmt},
                "target": {
                    "fieldName": target,
                    "displayName": target_label,
                    "format": fmt,
                    "change": {
                        "type": "percent",
                        "style": {
                            "rules": [
                                {"condition": {"operator": ">"}, "foreground": above},
                                {"condition": {"operator": "<"}, "foreground": below},
                            ]
                        },
                    },
                },
            },
            "frame": _frame(title, description),
        },
    }


def trend(
    name: str,
    dataset: str,
    series: Sequence[Field],
    title: str,
    description: str,
    format: str,
    colours: Sequence[str] = (BLUE, GREY),
    x: Field = ("month", "Month"),
) -> Widget:
    """Lines per month; by convention blue is this year and grey last year.
    ``x`` swaps the time axis (e.g. ``["week_start", "Week"]`` for weekly data)."""
    return {
        "name": name,
        "queries": [_query(dataset, [_column(x[0])] + [_measure(s) for s, _ in series])],
        "spec": {
            "version": 3,
            "widgetType": "line",
            "encodings": {
                "x": _month_axis(x),
                "y": {
                    "scale": {"type": "quantitative"},
                    "format": number_format(format),
                    "fields": [{"fieldName": s, "displayName": label} for s, label in series],
                    "axis": _HIDDEN_AXIS,
                },
            },
            "frame": _frame(title, description),
            "mark": {"colors": list(colours)},
        },
    }


def month_bars(
    name: str,
    dataset: str,
    measure: Field,
    title: str,
    description: str,
    format: str,
    colour: str = BLUE,
) -> Widget:
    return {
        "name": name,
        "queries": [_query(dataset, [_column("month"), _measure(measure[0])])],
        "spec": {
            "version": 3,
            "widgetType": "bar",
            "encodings": {
                "x": _month_axis(),
                "y": {
                    "fieldName": measure[0],
                    "displayName": measure[1],
                    "scale": {"type": "quantitative"},
                    "format": number_format(format),
                    "axis": _HIDDEN_AXIS,
                },
            },
            "frame": _frame(title, description),
            "mark": {"colors": [colour]},
        },
    }


def stacked_month_bars(
    name: str, dataset: str, series: Sequence[Field], title: str, description: str, format: str
) -> Widget:
    return {
        "name": name,
        "queries": [_query(dataset, [_column("month")] + [_measure(s) for s, _ in series])],
        "spec": {
            "version": 3,
            "widgetType": "bar",
            "encodings": {
                "x": _month_axis(),
                "y": {
                    "scale": {"type": "quantitative"},
                    "format": number_format(format),
                    "fields": [{"fieldName": s, "displayName": label} for s, label in series],
                    "axis": _HIDDEN_AXIS,
                },
            },
            "frame": _frame(title, description),
            "mark": {"layout": "stack"},
        },
    }


def area(
    name: str,
    dataset: str,
    measure: Field,
    colour_by: Field,
    title: str,
    description: str,
    format: str,
) -> Widget:
    """Stacked area per month, one colour per category (e.g. region)."""
    return {
        "name": name,
        "queries": [
            _query(dataset, [_column("month"), _column(colour_by[0]), _measure(measure[0])])
        ],
        "spec": {
            "version": 3,
            "widgetType": "area",
            "encodings": {
                "x": _month_axis(),
                "y": {
                    "fieldName": measure[0],
                    "displayName": measure[1],
                    "scale": {"type": "quantitative"},
                    "format": number_format(format),
                    "axis": _HIDDEN_AXIS,
                },
                "color": {
                    "fieldName": colour_by[0],
                    "displayName": colour_by[1],
                    "scale": {"type": "categorical"},
                },
            },
            "frame": _frame(title, description),
        },
    }


def heatmap(
    name: str,
    dataset: str,
    x: Field,
    y: Field,
    measure: Field,
    title: str,
    description: str,
    format: str,
) -> Widget:
    return {
        "name": name,
        "queries": [_query(dataset, [_column(y[0]), _column(x[0]), _measure(measure[0])])],
        "spec": {
            "version": 3,
            "widgetType": "heatmap",
            "encodings": {
                "x": {
                    "fieldName": x[0],
                    "displayName": x[1],
                    "scale": {"type": "categorical"},
                    "axis": _HIDDEN_AXIS,
                },
                "y": {
                    "fieldName": y[0],
                    "displayName": y[1],
                    "scale": {"type": "categorical"},
                    "axis": _HIDDEN_AXIS,
                },
                "color": {
                    "fieldName": measure[0],
                    "displayName": measure[1],
                    "format": number_format(format),
                    "scale": {"type": "quantitative", "colorRamp": HEATMAP_RAMP},
                },
            },
            "frame": _frame(title, description),
        },
    }


def movers(
    name: str,
    dataset: str,
    category: Field,
    value: Field,
    title: str,
    description: str,
    labels: Sequence[str] = ("Growing", "Declining"),
) -> Widget:
    """Horizontal bars of a change from a SQL dataset with a `direction` column (green / red)."""
    return {
        "name": name,
        "queries": [
            _query(
                dataset,
                [_column(category[0]), _column(value[0]), _column("direction")],
                disaggregated=True,
            )
        ],
        "spec": {
            "version": 3,
            "widgetType": "bar",
            "encodings": {
                "x": {
                    "fieldName": value[0],
                    "displayName": value[1],
                    "scale": {"type": "quantitative"},
                    "format": number_format("pct"),
                    "axis": _HIDDEN_AXIS,
                },
                "y": _categories(category),
                "color": {
                    "fieldName": "direction",
                    "displayName": "Direction",
                    "scale": {
                        "type": "categorical",
                        "mappings": [
                            {"value": labels[0], "color": GREEN},
                            {"value": labels[1], "color": RED},
                        ],
                    },
                },
                "label": {"show": True},
            },
            "frame": _frame(title, description),
        },
    }


def bars_cy_ly(
    name: str,
    dataset: str,
    category: Field,
    current: Field,
    last_year: Field,
    title: str,
    description: str,
    format: str,
) -> Widget:
    """Grouped bars per category: blue this year, grey last year."""
    return {
        "name": name,
        "queries": [
            _query(dataset, [_column(category[0]), _measure(current[0]), _measure(last_year[0])])
        ],
        "spec": {
            "version": 3,
            "widgetType": "bar",
            "encodings": {
                "x": {
                    "scale": {"type": "quantitative"},
                    "format": number_format(format),
                    "fields": [
                        {"fieldName": current[0], "displayName": current[1]},
                        {"fieldName": last_year[0], "displayName": last_year[1]},
                    ],
                    "axis": _HIDDEN_AXIS,
                },
                "y": _categories(category),
            },
            "frame": _frame(title, description),
            "mark": {"colors": [BLUE, GREY], "layout": "group"},
        },
    }


def bars(
    name: str,
    dataset: str,
    category: Field,
    measure: Field,
    title: str,
    description: str,
    format: str,
    colour: str = BLUE,
) -> Widget:
    """Horizontal bars of one measure per category, largest first, labelled."""
    return {
        "name": name,
        "queries": [_query(dataset, [_column(category[0]), _measure(measure[0])])],
        "spec": {
            "version": 3,
            "widgetType": "bar",
            "encodings": {
                "x": {
                    "fieldName": measure[0],
                    "displayName": measure[1],
                    "scale": {"type": "quantitative"},
                    "format": number_format(format),
                    "axis": _HIDDEN_AXIS,
                },
                "y": _categories(category),
                "label": {"show": True},
            },
            "mark": {"colors": [colour]},
            "frame": _frame(title, description),
        },
    }


def scatter(
    name: str,
    dataset: str,
    x: Field,
    y: Field,
    colour_by: Field,
    title: str,
    description: str,
    x_format: str,
    y_format: str,
) -> Widget:
    return {
        "name": name,
        "queries": [_query(dataset, [_column(colour_by[0]), _measure(x[0]), _measure(y[0])])],
        "spec": {
            "version": 3,
            "widgetType": "scatter",
            "encodings": {
                "x": {
                    "fieldName": x[0],
                    "displayName": x[1],
                    "scale": {"type": "quantitative"},
                    "format": number_format(x_format),
                },
                "y": {
                    "fieldName": y[0],
                    "displayName": y[1],
                    "scale": {"type": "quantitative"},
                    "format": number_format(y_format),
                },
                "color": {
                    "fieldName": colour_by[0],
                    "displayName": colour_by[1],
                    "scale": {"type": "categorical"},
                },
            },
            "mark": {"opacity": 0.85},
            "frame": _frame(title, description),
        },
    }


def scorecard(
    name: str,
    dataset: str,
    columns: Sequence[Sequence[str | None]],
    title: str,
    description: str,
) -> Widget:
    """Table from a SQL dataset; columns = [field, label, format?, style?]."""
    encoded = []
    for column in columns:
        field, label, fmt, style = [*column, None, None][:4]
        spec: dict[str, Any] = {"fieldName": field, "displayName": label}
        if fmt:
            spec["format"] = number_format(fmt)
        if style:
            spec["style"] = table_style(style)
        encoded.append(spec)
    return {
        "name": name,
        "queries": [_query(dataset, [_column(str(c[0])) for c in columns], disaggregated=True)],
        "spec": {
            "version": 2,
            "widgetType": "table",
            "encodings": {"columns": encoded},
            "frame": _frame(title, description),
        },
    }


def status_table(name: str) -> Widget:
    """The About page's data status (dataset `data_status`: item, detail)."""
    return {
        "name": name,
        "queries": [
            _query("data_status", [_column("item"), _column("detail")], disaggregated=True)
        ],
        "spec": {
            "version": 2,
            "widgetType": "table",
            "encodings": {
                "columns": [
                    {"fieldName": "item", "displayName": "Item"},
                    {"fieldName": "detail", "displayName": "Status"},
                ]
            },
            "frame": _frame("Data status", "Full dataset; filters don't apply"),
        },
    }
