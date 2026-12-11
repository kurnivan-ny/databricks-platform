import pytest
from platform_common.dashboards import build
from platform_common.dashboards.sql import expand_macros, parameter, query_lines
from platform_common.dashboards.theme import BETTER, UI_SETTINGS
from platform_common.dashboards.widgets import kpi, scorecard

MINIMAL = {
    "project": "demo",
    "schedule": "Daily 06:00 UTC",
    "datasets": [
        {"name": "m", "display": "Metrics", "metric_view": "demo_metrics"},
        {
            "name": "s",
            "display": "Scorecard",
            "parameters": ["period", "region"],
            "sql": "SELECT 1\n",
        },
    ],
    "pages": [
        {
            "name": "main",
            "title": "Main",
            "widgets": [
                {"type": "text", "name": "header", "at": [0, 0, 9, 2], "markdown": "## Demo\n"},
                {"type": "freshness", "name": "fresh", "at": [9, 0, 3, 2]},
                {
                    "type": "bars",
                    "name": "by_store",
                    "at": [0, 2, 6, 6],
                    "dataset": "m",
                    "category": ["store_name", "Store"],
                    "measure": ["net_sales", "Net sales"],
                    "title": "Net sales by store",
                    "description": "Highest first",
                    "format": "usd",
                    "colour": "amber",
                },
            ],
        },
        {
            "name": "filters",
            "title": "Filters",
            "type": "filters",
            "widgets": [
                {
                    "type": "filter",
                    "name": "filter_month",
                    "at": [0, 0, 3, 2],
                    "title": "Month",
                    "widget": "date_range",
                    "field": "month",
                    "fields_on": ["m"],
                    "params_on": ["s"],
                    "param": "period",
                    "default": "last_3_complete_months",
                }
            ],
        },
    ],
}


def test_build_minimal_spec():
    board = build(MINIMAL)
    assert board["uiSettings"] == UI_SETTINGS
    metric, sql = board["datasets"]
    assert metric["asset_name"] == "__CATALOG__.__SEMANTIC_SCHEMA__.demo_metrics"
    assert sql["queryLines"] == ["SELECT 1\n"]
    assert [p["keyword"] for p in sql["parameters"]] == ["period", "region"]
    main, filters = board["pages"]
    assert main["pageType"] == "PAGE_TYPE_CANVAS"
    assert filters["pageType"] == "PAGE_TYPE_GLOBAL_FILTERS"
    assert "layoutVersion" not in main
    fresh = main["layout"][1]["widget"]
    assert fresh["spec"]["frame"]["description"] == "Daily 06:00 UTC · status on About"
    bars = main["layout"][2]
    assert bars["position"] == {"x": 0, "y": 2, "width": 6, "height": 6}
    assert bars["widget"]["spec"]["mark"]["colors"] == ["#F2A600"]
    month = filters["layout"][0]["widget"]
    assert [q["name"] for q in month["queries"]] == ["filter_month_m", "filter_month_s"]
    assert month["spec"]["selection"]["defaultSelection"]["range"]["min"] == {"value": "now-3M/M"}


def test_layout_version_is_optional():
    board = build({**MINIMAL, "layout_version": "GRID_V1"})
    assert {p["layoutVersion"] for p in board["pages"]} == {"GRID_V1"}


def test_unknown_widget_type_and_format_fail():
    bad = {
        **MINIMAL,
        "pages": [
            {
                "name": "p",
                "title": "P",
                "widgets": [{"type": "pie", "name": "x", "at": [0, 0, 1, 1]}],
            }
        ],
    }
    with pytest.raises(ValueError, match="unknown type"):
        build(bad)
    with pytest.raises(ValueError, match="unknown format"):
        kpi("k", "m", "a", "a_py", "A", "", "euro")


def test_kpi_colours_follow_better():
    rules = kpi("k", "m", "cost", "cost_py", "Cost", "", "usd", better="down")["spec"]["encodings"]
    colours = [r["foreground"] for r in rules["target"]["change"]["style"]["rules"]]
    assert tuple(colours) == BETTER["down"]


def test_scorecard_columns_take_optional_format_and_style():
    columns = scorecard("t", "s", [["store", "Store"], ["sales_yoy", "YoY", None, "yoy"]], "T", "D")
    encoded = columns["spec"]["encodings"]["columns"]
    assert encoded[0] == {"fieldName": "store", "displayName": "Store"}
    assert "format" not in encoded[1]
    assert encoded[1]["style"]["rules"][0]["foregroundColor"] == "#E5484D"


def test_macros_expand_with_the_last_name_part_as_alias():
    sql = expand_macros("SELECT @yoy(p.sales_yoy), @yoy_pts(m_pts), @money(budget), @pct(att)")
    assert "END AS sales_yoy" in sql
    assert "'%+.1f%%'" in sql
    assert "'%+.1f pts'" in sql and "END AS m_pts" in sql
    assert "/ 1000000, 1), 'M')" in sql and "END AS budget" in sql
    assert "format_string('%.1f%%'" in sql and "END AS att" in sql
    assert "@" not in sql


def test_query_lines_keep_newlines():
    assert query_lines("SELECT 1\nFROM t") == ["SELECT 1\n", "FROM t"]
    assert query_lines("SELECT 1\n") == ["SELECT 1\n"]


def test_parameters():
    assert parameter("period")["complexType"] == "RANGE"
    assert parameter("store")["complexType"] == "MULTI"


def test_trend_axis_defaults_to_month_and_can_be_a_week():
    from platform_common.dashboards.widgets import trend

    monthly = trend("t", "m", [["a", "A"]], "T", "D", "num")
    assert monthly["spec"]["encodings"]["x"]["fieldName"] == "month"
    weekly = trend("t", "m", [["a", "A"]], "T", "D", "num", x=("week_start", "Week"))
    assert weekly["spec"]["encodings"]["x"]["displayName"] == "Week"
    assert weekly["queries"][0]["query"]["fields"][0]["name"] == "week_start"
