"""Static consistency checks across the bundle, table registry, metric views and
dashboard. These catch most deploy-time mistakes without touching a workspace."""

import json
import re

import pytest
import yaml
from platform_common.metric_views import (
    dimension_names,
    load_definitions,
    measure_names,
)
from platform_common.tables import load_registry
from platform_common.templating import render

VALUES = {
    "catalog": "dev",
    "bronze_schema": "bronze",
    "silver_schema": "silver",
    "gold_schema": "gold",
}
REQUESTED_KPIS = {
    "net_sales",
    "same_store_sales_growth",
    "gross_margin",
    "gross_margin_pct",
    "sales_per_m2",
    "traffic",
    "conversion_rate",
    "atv",
    "upt",
    "asp",
    "return_rate",
    "discount_rate",
}


SEM = "__CATALOG__.__SEMANTIC_SCHEMA__."
# phase 13.2: each view has a month-filtered dataset, most also an all-months twin for the trends
PHASE_13_2_ASSETS = {
    "hourly_metrics": SEM + "sales_hourly_metrics",
    "hourly_trend": SEM + "sales_hourly_metrics",
    "basket_metrics": SEM + "sales_basket_metrics",
    "basket_trend": SEM + "sales_basket_metrics",
    "category_basket_metrics": SEM + "sales_basket_category_metrics",
    "pair_metrics": SEM + "sales_basket_pair_metrics",
    "calendar_metrics": SEM + "sales_calendar_metrics",
    "calendar_trend": SEM + "sales_calendar_metrics",
    "payment_metrics": SEM + "sales_payment_metrics",
    "payment_trend": SEM + "sales_payment_metrics",
    "void_metrics": SEM + "sales_void_metrics",
    "void_trend": SEM + "sales_void_metrics",
    "giftcard_metrics": SEM + "sales_giftcard_metrics",
    "giftcard_trend": SEM + "sales_giftcard_metrics",
    "web_metrics": SEM + "sales_web_metrics",
    "web_trend": SEM + "sales_web_metrics",
    "online_order_metrics": SEM + "sales_online_order_metrics",
    "online_order_trend": SEM + "sales_online_order_metrics",
    "o2o_metrics": SEM + "sales_o2o_metrics",
    "o2o_trend": SEM + "sales_o2o_metrics",
}


@pytest.fixture(scope="module")
def metric_views(request):
    directory = request.path.parents[2] / "src" / "metric_views"
    return {
        d.name: yaml.safe_load(render(d.yaml_text, VALUES)) for d in load_definitions(directory)
    }


@pytest.fixture(scope="module")
def dashboard(request):
    path = request.path.parents[2] / "dashboards" / "sales_overview.lvdash.json"
    return json.loads(path.read_text(encoding="utf-8"))


# ------------------------------------------------------------------ bundle

# Bundle, job, registry, ingestion and SQL rules shared by every project are in
# shared/tests/test_projects.py. Below: what is specific to sales.


def test_dashboard_name_carries_the_dev_prefix(project_dir):
    text = (project_dir / "resources" / "dashboard.yml").read_text(encoding="utf-8")
    assert "${var.name_prefix}" in text and "${bundle.target}]" not in text


# ------------------------------------------------------------------ metric views


def test_all_requested_kpis_and_yoy_exist(metric_views):
    measures = measure_names(metric_views["sales_store_metrics"])
    assert measures >= REQUESTED_KPIS
    for kpi in REQUESTED_KPIS - {"same_store_sales_growth"}:
        assert f"{kpi}_py" in measures, f"missing prior-year measure for {kpi}"
        assert {f"{kpi}_yoy", f"{kpi}_yoy_pts"} & measures, f"missing YoY measure for {kpi}"
    assert {"gross_margin_pct", "net_sales_yoy"} <= measure_names(
        metric_views["sales_category_metrics"]
    )


def test_metric_view_sources_are_gold_registry_tables(metric_views, project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    gold = {t.name for t in registry.tables if t.layer == "gold"}
    for spec in metric_views.values():
        catalog, schema, table = spec["source"].split(".")
        assert (catalog, schema) == ("dev", "gold") and table in gold


# ------------------------------------------------------------------ dashboard


def test_dashboard_datasets_are_tokenised_metric_views(dashboard):
    assets = {d["name"]: d["asset_name"] for d in dashboard["datasets"] if "asset_name" in d}
    assert (
        assets
        == {
            "store_metrics": "__CATALOG__.__SEMANTIC_SCHEMA__.sales_store_metrics",
            # same metric view, not bound to the month filter: trend charts keep every month
            "store_trend": "__CATALOG__.__SEMANTIC_SCHEMA__.sales_store_metrics",
            "category_metrics": "__CATALOG__.__SEMANTIC_SCHEMA__.sales_category_metrics",
            # phase 8: online / omnichannel (store x month x channel), with an all-months twin
            "online_metrics": "__CATALOG__.__SEMANTIC_SCHEMA__.sales_channel_metrics",
            "online_trend": "__CATALOG__.__SEMANTIC_SCHEMA__.sales_channel_metrics",
        }
        | PHASE_13_2_ASSETS
    )


def test_month_filter_defaults_to_recent_months_and_skips_trend_dataset(dashboard):
    """KPI periods need LY data; trends keep full history (region/store filters still apply)."""
    filters = next(p for p in dashboard["pages"] if p["pageType"] == "PAGE_TYPE_GLOBAL_FILTERS")
    widgets = {i["widget"]["name"]: i["widget"] for i in filters["layout"]}
    month = widgets.pop("filter_month")
    assert month["spec"]["selection"]["defaultSelection"]["range"]["min"]["value"].startswith(
        "now-"
    )
    assert "store_trend" not in {q["query"]["datasetName"] for q in month["queries"]}
    for widget in widgets.values():
        assert "store_trend" in {q["query"]["datasetName"] for q in widget["queries"]}, widget[
            "name"
        ]
    trend_widgets = [
        i["widget"]["name"]
        for p in dashboard["pages"]
        for i in p["layout"]
        if any(q["query"]["datasetName"] == "store_trend" for q in i["widget"].get("queries", []))
    ]
    assert {"net_sales_trend", "sssg_trend", "traffic_trend", "conversion_trend"} <= set(
        trend_widgets
    )


def test_dashboard_sql_datasets_do_not_hard_code_a_catalog(dashboard):
    """SQL datasets address tables through the render tokens (or bare metric-view names,
    resolved by the bundle's dataset_catalog / dataset_schema), never dev. or prod."""
    for dataset in dashboard["datasets"]:
        if "queryLines" in dataset:
            sql = "".join(dataset["queryLines"])
            assert not re.search(r"\b(dev|prod)\.", sql), dataset["name"]
            assert all(line.endswith("\n") for line in dataset["queryLines"]), dataset["name"]


def test_dashboard_fields_exist_in_metric_views(dashboard, metric_views):
    view_of = {
        d["name"]: d["asset_name"].rsplit(".", 1)[1]
        for d in dashboard["datasets"]
        if "asset_name" in d
    }
    names = []
    for page in dashboard["pages"]:
        for item in page["layout"]:
            widget = item["widget"]
            names.append(widget["name"])
            if "multilineTextboxSpec" in widget:
                continue  # text widget: no query, no encodings
            if any(q["query"]["datasetName"] not in view_of for q in widget["queries"]):
                continue  # SQL dataset (freshness); its queries are run by verify_dashboards
            for q in widget["queries"]:
                spec = metric_views[view_of[q["query"]["datasetName"]]]
                for field in q["query"]["fields"]:
                    expr = field["expression"]
                    measure = re.fullmatch(r"MEASURE\(`(\w+)`\)", expr)
                    if measure:
                        assert measure.group(1) in measure_names(spec), (widget["name"], expr)
                    else:
                        assert expr.strip("`") in dimension_names(spec), (widget["name"], expr)
            encoded = json.dumps(widget["spec"]["encodings"])
            field_names = {f["name"] for q in widget["queries"] for f in q["query"]["fields"]}
            for used in re.findall(r'"fieldName": "(\w+)"', encoded):
                assert used in field_names, (widget["name"], used)
    assert len(names) == len(set(names)), "widget names must be unique"


def test_dashboard_has_light_and_dark_theme(dashboard):
    theme = dashboard["uiSettings"]["theme"]
    for key in ("canvasBackgroundColor", "widgetBackgroundColor", "fontColor"):
        assert set(theme[key]) == {"light", "dark"}, key
    assert len(theme["visualizationColors"]) == 8


def test_dashboard_pages_use_12_column_grid_without_overlaps(dashboard):
    for page in dashboard["pages"]:
        assert page["layoutVersion"] == "GRID_V1", page["name"]
        cells: dict[tuple[int, int], str] = {}
        for item in page["layout"]:
            p, name = item["position"], item["widget"]["name"]
            assert p["x"] >= 0 and p["x"] + p["width"] <= 12, name
            for x in range(p["x"], p["x"] + p["width"]):
                for y in range(p["y"], p["y"] + p["height"]):
                    assert (x, y) not in cells, f"{name} overlaps {cells.get((x, y))}"
                    cells[(x, y)] = name


def test_dashboard_has_one_global_filter_page_covering_both_datasets(dashboard):
    filter_pages = [p for p in dashboard["pages"] if p["pageType"] == "PAGE_TYPE_GLOBAL_FILTERS"]
    assert len(filter_pages) == 1
    widgets = [i["widget"] for i in filter_pages[0]["layout"]]
    assert all(w["spec"]["widgetType"].startswith("filter-") for w in widgets)
    month = next(w for w in widgets if w["name"] == "filter_month")
    assert {q["query"]["datasetName"] for q in month["queries"]} == {
        "store_metrics",
        "category_metrics",
        "online_metrics",
        "scorecard_sales",
        "scorecard_store",
        "scorecard_online",
        "movers_store",
        "movers_category",
        # phase 13.2: the metric-view datasets (not the all-months twins) and the scorecards
        "hourly_metrics",
        "basket_metrics",
        "category_basket_metrics",
        "pair_metrics",
        "calendar_metrics",
        "payment_metrics",
        "void_metrics",
        "giftcard_metrics",
        "web_metrics",
        "online_order_metrics",
        "o2o_metrics",
        "scorecard_hours",
        "scorecard_calendar",
        "scorecard_voids",
        "scorecard_o2o",
    }  # every dataset except the trends (they keep all months) and the freshness ones
    for widget in widgets:  # every filter reaches the movers charts too
        assert {"movers_store"} <= {q["query"]["datasetName"] for q in widget["queries"]}, widget[
            "name"
        ]
    canvas = [p for p in dashboard["pages"] if p["pageType"] == "PAGE_TYPE_CANVAS"]
    for page in canvas:  # no leftover page-level filters
        for item in page["layout"]:
            assert not item["widget"].get("spec", {}).get("widgetType", "").startswith("filter-")


def test_kpi_cards_show_current_last_year_and_change_percent(dashboard):
    for page in dashboard["pages"]:
        for item in page["layout"]:
            widget = item["widget"]
            if not widget["name"].startswith("kpi_"):
                continue
            encodings = widget["spec"]["encodings"]
            if widget["name"] == "kpi_sssg":
                # comparable net sales CY vs LY: the card's change % equals SSSG by definition
                assert encodings["value"]["fieldName"] == "comp_net_sales"
                assert encodings["target"]["fieldName"] == "comp_net_sales_py"
            assert encodings["target"]["fieldName"].endswith("_py"), widget["name"]
            change = encodings["target"]["change"]
            assert change["type"] == "percent", widget["name"]
            colour = {r["condition"]["operator"]: r["foreground"] for r in change["style"]["rules"]}
            good, bad = "#00A972", "#E5484D"
            lower_is_better = (
                "kpi_return_rate",
                "kpi_discount_rate",
                "kpi_online_return_rate",
                "kpi_void_rate",
                "kpi_online_cancel_rate",
                "kpi_uncollected_rate",
            )
            # liabilities and mix shares are neither good nor bad: one colour (blue)
            neutral = (
                "kpi_cash_share",
                "kpi_gift_card_breakage",
                "kpi_boris_share",
                "kpi_store_fulfilled_share",
            )
            if widget["name"] in neutral:
                assert colour[">"] == colour["<"], widget["name"]
            elif widget["name"] in lower_is_better:
                assert colour == {">": bad, "<": good}, widget["name"]
            else:
                assert colour == {">": good, "<": bad}, widget["name"]


def test_every_content_page_shows_data_freshness(dashboard):
    for page in dashboard["pages"]:
        if page["pageType"] != "PAGE_TYPE_CANVAS":
            continue
        datasets = {
            q["query"]["datasetName"]
            for i in page["layout"]
            for q in i["widget"].get("queries", [])
        }
        assert "data_freshness" in datasets, page["name"]


def test_dashboard_covers_requested_kpis(dashboard):
    text = json.dumps(dashboard)
    sql = "".join(line for d in dashboard["datasets"] for line in d.get("queryLines", []))
    for kpi in REQUESTED_KPIS:
        assert f"MEASURE(`{kpi}`)" in text or f"MEASURE({kpi})" in sql, kpi


def test_scorecards_show_dash_for_missing_last_year_and_follow_all_filters(dashboard):
    """Lakeview tables cannot restyle NULL, so scorecard datasets format YoY as text with a dash
    when there is no LY data. They aggregate per store, so month/store type bind to parameters."""
    datasets = {d["name"]: d for d in dashboard["datasets"]}
    filters = next(p for p in dashboard["pages"] if p["pageType"] == "PAGE_TYPE_GLOBAL_FILTERS")
    bindings = {
        (i["widget"]["name"], f["queryName"]): f
        for i in filters["layout"]
        for f in i["widget"]["spec"]["encodings"]["fields"]
    }
    for name in ("scorecard_sales", "scorecard_store"):
        sql = "".join(datasets[name]["queryLines"])
        assert "\u2014" in sql or "—" in sql
        assert ":period.min" in sql and "array_contains(:store_type" in sql
        assert {p["keyword"] for p in datasets[name]["parameters"]} == {"period", "store_type"}
        assert bindings[("filter_month", f"filter_month_{name}")]["parameterName"] == "period"
        assert (
            bindings[("filter_comparable", f"filter_comparable_{name}")]["parameterName"]
            == "store_type"
        )
        assert bindings[("filter_region", f"filter_region_{name}")]["fieldName"] == "region"
        assert bindings[("filter_store", f"filter_store_{name}")]["fieldName"] == "store_name"


def test_scorecard_yoy_text_is_coloured_by_sign(dashboard):
    """Font conditions in the shape Lakeview honours (verified in a render): text starting with
    "-" is red, with "+" green; the dash for "no LY" keeps the default ink."""
    for page in dashboard["pages"]:
        for item in page["layout"]:
            widget = item["widget"]
            if widget["name"] not in ("store_sales_scorecard", "store_performance_scorecard"):
                continue
            coloured = [c for c in widget["spec"]["encodings"]["columns"] if "style" in c]
            assert len(coloured) >= 4, widget["name"]
            for column in coloured:
                rules = {
                    r["condition"]["operand"]["value"]: r["foregroundColor"]
                    for r in column["style"]["rules"]
                    if r["condition"]["operator"] == "startswith"
                }
                assert rules == {"-": "#E5484D", "+": "#00A972"}, column["fieldName"]


# ------------------------------------------------------------------ core dimensions


def test_sales_does_not_own_or_read_store_and_product_master_data(project_dir):
    """Stores and products belong to core: sales reads gold.dim_store / dim_product only."""
    old = re.compile(r"sales_(stores|products)|sales_pos_(stores|products)")
    for path in (project_dir / "src").rglob("*"):
        if path.suffix in {".sql", ".yml", ".yaml", ".py"} and path.is_file():
            text = path.read_text(encoding="utf-8")
            if path.name == "tables.yml":  # the commented retire: list names the old objects
                lines = text.splitlines()
                text = " ".join(x for x in lines if not x.lstrip().startswith("#"))
            assert not old.search(text), path
    for path in (project_dir / "src" / "tables").rglob("*.sql"):
        assert "silver_schema}.sales_stores" not in path.read_text(encoding="utf-8")
        assert "silver_schema}.sales_products" not in path.read_text(encoding="utf-8")


def test_gold_facts_are_named_fct_and_read_the_dimensions(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    gold = {t.name: t for t in registry.tables if t.layer == "gold"}
    assert set(gold) == {
        "fct_sales_store_day",
        "fct_sales_store_month",
        "fct_sales_category_month",
        "fct_sales_product_day",  # phase 8
        "fct_sales_channel_month",  # phase 8
        "fct_sales_member_txn",
        # phase 13.2
        "fct_sales_calendar_day",
        "fct_sales_store_hour",
        "fct_sales_basket_month",
        "fct_sales_basket_category_month",
        "fct_sales_basket_pair_month",
        "fct_sales_payment_day",
        "fct_sales_void_day",
        "fct_sales_void_cashier_day",
        "fct_sales_web_day",
        "fct_sales_online_day",
        "fct_sales_o2o_day",
        "fct_sales_giftcard_day",
    }
    sql = {n: (registry.base_dir / t.sql).read_text(encoding="utf-8") for n, t in gold.items()}
    assert "gold_schema}.dim_store" in sql["fct_sales_store_day"]
    assert "gold_schema}.dim_product" in sql["fct_sales_category_month"]
    assert "store_name" not in sql["fct_sales_store_month"].split("SELECT")[-1]


# Region-level facts without a store: the web funnel and the category pairs (phase 13.2).
NO_STORE_VIEWS = {"sales_web_metrics", "sales_basket_pair_metrics"}


def test_metric_views_join_the_current_store_version(metric_views):
    for name, spec in metric_views.items():
        if name in NO_STORE_VIEWS:
            assert "joins" not in spec, name
            continue
        (join,) = spec["joins"]
        assert join["source"] == "dev.gold.dim_store"
        assert "store.is_current" in join["on"]
        dims = {d["name"]: d["expr"] for d in spec["dimensions"]}
        assert dims["region"] == "store.region" and dims["store_name"] == "store.store_name"


# ------------------------------------------------------------------ phase 8: online / omnichannel


def test_online_dashboard_uses_only_online_measures_and_keeps_trends_unfiltered(dashboard):
    widgets = {
        i["widget"]["name"]: i["widget"]
        for p in dashboard["pages"]
        for i in p["layout"]
        if p["name"] == "online"
    }
    cards = {n: w for n, w in widgets.items() if n.startswith("kpi_")}
    assert len(cards) == 6
    page_text = json.dumps(widgets)
    for forbidden in ("comp_net_sales", "sales_per_m2", "conversion_rate", "traffic"):
        assert forbidden not in page_text  # store KPIs stay on the store pages
    filters = next(p for p in dashboard["pages"] if p["pageType"] == "PAGE_TYPE_GLOBAL_FILTERS")
    month = next(i["widget"] for i in filters["layout"] if i["widget"]["name"] == "filter_month")
    assert "online_trend" not in {q["query"]["datasetName"] for q in month["queries"]}


def test_online_measures_exist_with_last_year(metric_views):
    spec = metric_views["sales_channel_metrics"]
    measures = measure_names(spec)
    for kpi in (
        "online_net_sales",
        "online_share",
        "online_sales_orders",
        "online_aov",
        "click_collect_share",
        "online_return_rate",
    ):
        assert {kpi, f"{kpi}_py"} <= measures, kpi
    assert {"online_net_sales_yoy", "online_share_yoy_pts", "online_aov_yoy"} <= measures
    assert {"channel", "fulfilment_source"} <= dimension_names(spec)


def test_channel_month_fact_covers_both_channels_and_store_month_stays_store_only(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    sql = {
        t.name: (registry.base_dir / t.sql).read_text(encoding="utf-8")
        for t in registry.tables
        if t.layer == "gold"
    }
    channel = sql["fct_sales_channel_month"]
    assert "channel = 'STORE'" not in channel and "channel = 'ONLINE'" not in channel
    assert "GROUP BY store_id, month, channel, region" in channel
    # the store KPIs keep reading physical stores in the STORE channel only
    assert "channel = 'STORE' AND NOT is_virtual" in sql["fct_sales_store_month"]
    assert "click_collect_transactions" in sql["fct_sales_store_day"]


def test_product_day_fact_is_tagged_and_keyed_by_channel(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    fact = next(t for t in registry.tables if t.name == "fct_sales_product_day")
    assert fact.column_tags["region"] in (
        {"row_scope": "region"},
        {"row_scope": "store_region"},
    )
    assert fact.column_tags["cogs"] == {"sensitivity": "confidential"}
    sql = (registry.base_dir / fact.sql).read_text(encoding="utf-8")
    assert "GROUP BY l.business_date, l.store_id, s.region, l.product_id, l.channel" in sql
    assert "gold_schema}.dim_store" in sql


# ------------------------------------------------------------------ phase 13.2
def test_phase_13_2_sources_and_load_types(project_dir):
    sources = yaml.safe_load((project_dir / "src" / "ingestion" / "sources.yml").read_text("utf-8"))
    entries = sources["tables"]
    by_table = {e["source"]: e for e in entries}
    for name in ("voids", "web_sessions_day", "online_order_cancellations", "gift_card_ledger"):
        assert by_table[name]["load"] == "append", name
    assert by_table["gift_cards"]["load"] == "update"
    assert "cash_counts" not in by_table  # store_ops (13.7)


def test_silver_transaction_lists_equal_the_bronze_quality_lists(project_dir):
    def lists(text):
        return {
            m.group(1): set(re.findall(r"'([A-Z_]+)'", m.group(0)))
            for m in re.finditer(
                r"(payment_method|order_origin|return_channel) IS NULL OR[^\n]*", text
            )
        }

    tables = (project_dir / "src" / "tables" / "tables.yml").read_text("utf-8")
    silver = lists(tables)
    assert set(silver) == {"payment_method", "order_origin", "return_channel"}
    dq = yaml.safe_load((project_dir / "src" / "quality" / "dq_checks.yml").read_text("utf-8"))
    text = json.dumps(dq)
    for column, values in silver.items():
        assert all(v in text for v in values), column


def test_phase_13_2_facts_carry_the_region_row_scope(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    new = {
        t.name: t for t in registry.tables if t.layer == "gold" and t.name.startswith("fct_sales_")
    }
    for name in (
        "fct_sales_store_hour",
        "fct_sales_payment_day",
        "fct_sales_void_day",
        "fct_sales_void_cashier_day",
        "fct_sales_o2o_day",
        "fct_sales_giftcard_day",
        "fct_sales_calendar_day",
    ):
        assert new[name].column_tags["region"] in (
            {"row_scope": "region"},
            {"row_scope": "store_region"},
        ), name


def test_ext_kpis_have_a_measure_in_a_sales_view(metric_views):
    from sales.kpis import EXT_KPIS

    measures = {m["name"] for spec in metric_views.values() for m in spec["measures"]}
    assert set(EXT_KPIS) <= measures
