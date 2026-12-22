"""Dashboard spec (YAML) -> Lakeview dashboard JSON.

A spec lists the datasets and, per page, the widgets with their grid position. Widget keys
are the arguments of the builder in `widgets.py` (or `filters.py` on the filters page);
`[field, label]` lists are field pairs. See docs/dashboards.md for an example.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from platform_common import kpi_catalog
from platform_common.dashboards import filters, widgets
from platform_common.dashboards.sql import parameter, query_lines
from platform_common.dashboards.status import data_status_datasets
from platform_common.dashboards.theme import UI_SETTINGS, colour

# Metric views live in the semantic schema; the tokens are rendered per target.
METRIC_VIEW_PREFIX = "__CATALOG__.__SEMANTIC_SCHEMA__."

PAGE_TYPES = {"canvas": "PAGE_TYPE_CANVAS", "filters": "PAGE_TYPE_GLOBAL_FILTERS"}

BUILDERS: dict[str, Callable[..., dict[str, Any]]] = {
    "text": widgets.text,
    "kpi_definitions": widgets.text,
    "owner": widgets.owner,
    "freshness": widgets.freshness,
    "status": widgets.status_table,
    "kpi": widgets.kpi,
    "trend": widgets.trend,
    "month_bars": widgets.month_bars,
    "stacked_month_bars": widgets.stacked_month_bars,
    "area": widgets.area,
    "heatmap": widgets.heatmap,
    "movers": widgets.movers,
    "bars_cy_ly": widgets.bars_cy_ly,
    "bars": widgets.bars,
    "scatter": widgets.scatter,
    "scorecard": widgets.scorecard,
    "filter": filters.global_filter,
}

# Keys holding [field, label] pairs; turned into tuples.
_PAIRS = {"measure", "colour_by", "x", "y", "category", "value", "current", "last_year"}


def load(path: Path) -> dict[str, Any]:
    spec = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(spec, dict):
        raise ValueError(f"{path}: a dashboard spec must be a mapping")
    return spec


def _dataset(entry: dict[str, Any]) -> dict[str, Any]:
    dataset: dict[str, Any] = {"name": entry["name"], "displayName": entry["display"]}
    if "metric_view" in entry:
        dataset["asset_name"] = METRIC_VIEW_PREFIX + entry["metric_view"]
        return dataset
    dataset["queryLines"] = query_lines(entry["sql"])
    if entry.get("parameters"):
        dataset["parameters"] = [parameter(p) for p in entry["parameters"]]
    return dataset


def _widget(entry: dict[str, Any], spec: dict[str, Any]) -> dict[str, Any]:
    args = {k: v for k, v in entry.items() if k not in ("type", "at")}
    kind = entry["type"]
    if kind not in BUILDERS:
        raise ValueError(f"widget {args.get('name')}: unknown type {kind!r}")
    for key in _PAIRS & args.keys():
        if isinstance(args[key], list):
            args[key] = tuple(args[key])
    if "series" in args:
        args["series"] = [tuple(s) for s in args["series"]]
    for key in ("colour", "colours"):
        if key in args:
            value = args[key]
            args[key] = [colour(c) for c in value] if isinstance(value, list) else colour(value)
    if kind == "kpi_definitions":
        # The definitions come from catalog/kpis.yml: the KPIs this dashboard reads.
        args["markdown"] = kpi_catalog.about_markdown(spec)
    if kind == "freshness":
        args.setdefault("schedule", spec["schedule"])
    if kind == "owner":
        args.setdefault("project", spec["project"])
    widget = BUILDERS[kind](**args)
    x, y, width, height = entry["at"]
    if height == "auto":
        height = kpi_catalog.estimate_height(args["markdown"], width)
    return {"widget": widget, "position": {"x": x, "y": y, "width": width, "height": height}}


def _flow(widgets_: list[dict[str, Any]], page: dict[str, Any]) -> list[dict[str, Any]]:
    """Move the widgets below an auto-height widget down by the rows it grew.

    The spec places later widgets as if an auto widget took one row (`at: [.., y, .., auto]`)."""
    for entry, built in zip(page["widgets"], widgets_, strict=True):
        if entry["at"][3] == "auto":
            grow = built["position"]["height"] - 1
            for other in widgets_:
                if other["position"]["y"] > built["position"]["y"]:
                    other["position"]["y"] += grow
    return widgets_


def _expand_datasets(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``- {data_status: sales}`` stands for the two datasets of ``semantic.data_status``;
    an optional ``extra:`` adds dashboard-only status rows (see ``status.py``)."""
    expanded: list[dict[str, Any]] = []
    for entry in entries:
        if "data_status" in entry:
            unknown = set(entry) - {"data_status", "extra"}
            if unknown:
                raise ValueError(f"data_status dataset: unknown keys {sorted(unknown)}")
            expanded += data_status_datasets(entry["data_status"], entry.get("extra"))
        else:
            expanded.append(entry)
    return expanded


def build(spec: dict[str, Any]) -> dict[str, Any]:
    """The dashboard JSON for a spec (datasets, pages, the shared theme)."""
    pages = []
    for page in spec["pages"]:
        built: dict[str, Any] = {
            "name": page["name"],
            "displayName": page["title"],
            "pageType": PAGE_TYPES[page.get("type", "canvas")],
        }
        if spec.get("layout_version"):
            built["layoutVersion"] = spec["layout_version"]
        built["layout"] = _flow([_widget(w, spec) for w in page["widgets"]], page)
        pages.append(built)
    return {
        "datasets": [_dataset(d) for d in _expand_datasets(spec["datasets"])],
        "pages": pages,
        "uiSettings": UI_SETTINGS,
    }


def build_file(path: Path) -> dict[str, Any]:
    return build(load(path))
