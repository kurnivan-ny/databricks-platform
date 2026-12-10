"""Global filters (the dashboard's Filters panel), bound to fields and SQL parameters."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from platform_common.dashboards.theme import DEFAULTS

WIDGET_TYPES = {
    "date_range": "filter-date-range-picker",
    "multi_select": "filter-multi-select",
}


def global_filter(
    name: str,
    title: str,
    widget: str,
    field: str,
    fields_on: Sequence[str] = (),
    params_on: Sequence[str] = (),
    param: str | None = None,
    default: str | None = None,
) -> dict[str, Any]:
    """One filter on the global panel.

    fields_on: datasets filtered by the column `field` (metric views, SQL columns).
    params_on: SQL datasets that receive the selection as the parameter `param`.
    default:   a key of theme.DEFAULTS (e.g. last_3_complete_months, closed_month).
    """
    if params_on and not param:
        raise ValueError(f"filter {name}: params_on needs param")
    queries: list[dict[str, Any]] = []
    encodings: list[dict[str, Any]] = []
    for dataset in fields_on:
        query_name = f"{name}_{dataset}"
        queries.append(
            {
                "name": query_name,
                "query": {
                    "datasetName": dataset,
                    "fields": [{"name": field, "expression": f"`{field}`"}],
                    "disaggregated": False,
                },
            }
        )
        encodings.append({"fieldName": field, "displayName": title, "queryName": query_name})
    for dataset in params_on:
        query_name = f"{name}_{dataset}"
        queries.append(
            {
                "name": query_name,
                "query": {
                    "datasetName": dataset,
                    "parameters": [{"name": param, "keyword": param}],
                    "disaggregated": False,
                },
            }
        )
        encodings.append({"parameterName": param, "queryName": query_name})
    spec: dict[str, Any] = {
        "version": 2,
        "widgetType": WIDGET_TYPES[widget],
        "encodings": {"fields": encodings},
        "frame": {"showTitle": True, "title": title},
    }
    if default:
        spec["selection"] = {"defaultSelection": DEFAULTS[default]}
    return {"name": name, "queries": queries, "spec": spec}
