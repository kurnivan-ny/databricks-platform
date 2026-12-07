"""Static consistency checks across the bundle, table registry, metric views and
dashboard. These catch most deploy-time mistakes without touching a workspace."""

import json
import re
import sys

import pytest
import yaml
from platform_common.ingestion import load_sources, validate_sources
from platform_common.metric_views import (
    dimension_names,
    load_definitions,
    measure_names,
    validate_spec,
)
from platform_common.tables import load_registry, validate_registry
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
HARDCODED_CATALOG = re.compile(r"\b(dev|prod)\.(bronze|silver|gold)\b")


@pytest.fixture(scope="module")
def bundle(request):
    path = request.path.parents[2] / "databricks.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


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


def test_targets_map_to_catalogs(bundle):
    assert bundle["targets"]["dev"]["variables"]["catalog"] == "dev"
    assert bundle["targets"]["prod"]["variables"]["catalog"] == "prod"
    assert bundle["targets"]["prod"]["mode"] == "production"


def test_prod_names_have_no_prefix_and_carry_environment_tag(bundle, project_dir):
    """PROD resources keep plain names; the environment lives in tags and the folder."""
    assert bundle["variables"]["name_prefix"]["default"] == ""
    assert "name_prefix" not in bundle["targets"]["prod"].get("variables", {})
    assert bundle["targets"]["dev"]["variables"]["name_prefix"] == "[dev] "
    for target in ("dev", "prod"):
        assert bundle["targets"][target]["presets"]["tags"]["environment"] == target
    resources = "\n".join(
        (project_dir / "resources" / f).read_text(encoding="utf-8")
        for f in ("job.yml", "dashboard.yml")
    )
    assert "${bundle.target}]" not in resources
    assert resources.count("${var.name_prefix}") == 2


def test_no_workspace_host_or_secrets_in_bundle(project_dir):
    text = "\n".join(p.read_text(encoding="utf-8") for p in project_dir.rglob("*.yml"))
    assert "host:" not in text
    assert not re.search(r"dapi[0-9a-f]{20,}", text), "personal access token committed!"


def test_job_tasks_use_known_entrypoint_commands(project_dir):
    sys.path.insert(0, str(project_dir / "src" / "jobs"))
    import entrypoint
    from platform_common import job_entrypoint

    commands = {**job_entrypoint.COMMANDS, **entrypoint.EXTRA}
    job = yaml.safe_load((project_dir / "resources" / "job.yml").read_text())["resources"]["jobs"][
        "sales_daily"
    ]
    for task in job["tasks"]:
        params = task["spark_python_task"]["parameters"]
        assert params[0] in commands, task["task_key"]
        assert any(p.startswith("--catalog=${var.catalog}") for p in params)
        argv = [re.sub(r"\$\{[^}]+\}", "dev", p) for p in params]
        argv = [re.sub(r"\{\{[^}]+\}\}", "false", p) for p in argv]
        args = job_entrypoint.parse_args("sales", argv, commands)
        assert args.catalog == "dev"


# ------------------------------------------------------------------ table registry


def test_table_registry_is_valid(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    assert validate_registry(registry) == []


def test_registry_order_respects_dependencies(project_dir):
    """Every table read is built earlier in the registry or loaded by the ingest task."""
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    sources = load_sources(project_dir / "src" / "ingestion" / "sources.yml")
    built: set[str] = {t.target for t in sources.tables}
    for spec in registry.tables:
        if spec.sql:
            sql = (registry.base_dir / spec.sql).read_text(encoding="utf-8")
            for referenced in re.findall(r"\$\{\w+\}\.\$\{\w+\}\.(\w+)", sql):
                assert referenced in built, f"{spec.name} reads {referenced} before it is built"
        built.add(spec.name)


def test_ingestion_config_is_valid_and_job_ingests_before_silver(project_dir):
    sources = load_sources(project_dir / "src" / "ingestion" / "sources.yml")
    assert validate_sources(sources) == []
    job = yaml.safe_load((project_dir / "resources" / "job.yml").read_text())["resources"]["jobs"][
        "sales_daily"
    ]
    tasks = {t["task_key"]: t for t in job["tasks"]}
    params = tasks["ingest_neon"]["spark_python_task"]["parameters"]
    assert params[0] == "ingest"
    assert "--secret-scope=${var.neon_secret_scope}" in params
    assert tasks["build_silver"]["depends_on"] == [{"task_key": "ingest_neon"}]


def test_both_targets_read_the_single_neon_branch(bundle):
    """Neon has one branch (main); DEV and PROD read it with the read-only login."""
    for target in ("dev", "prod"):
        assert bundle["targets"][target]["variables"]["neon_secret_scope"] == "neon-prod"


def test_sql_has_no_hardcoded_catalogs(project_dir):
    for path in (project_dir / "src").rglob("*.sql"):
        assert not HARDCODED_CATALOG.search(path.read_text(encoding="utf-8")), path


# ------------------------------------------------------------------ metric views


def test_metric_views_are_valid(metric_views):
    assert set(metric_views) == {"sales_store_metrics", "sales_category_metrics"}
    for name, spec in metric_views.items():
        assert validate_spec(spec) == [], name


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
    assert assets == {
        "store_metrics": "__CATALOG__.__GOLD_SCHEMA__.sales_store_metrics",
        # same metric view, not bound to the month filter: trend charts keep every month
        "store_trend": "__CATALOG__.__GOLD_SCHEMA__.sales_store_metrics",
        "category_metrics": "__CATALOG__.__GOLD_SCHEMA__.sales_category_metrics",
    }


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


def test_dashboard_sql_datasets_use_bare_names(dashboard):
    """SQL datasets (freshness) must not hard-code a catalog: the bundle's dataset_catalog /
    dataset_schema resolve them per target."""
    for dataset in dashboard["datasets"]:
        if "queryLines" in dataset:
            sql = "".join(dataset["queryLines"])
            assert "__CATALOG__" not in sql and not re.search(r"\b(dev|prod)\.", sql), dataset[
                "name"
            ]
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
        "scorecard_sales",
        "scorecard_store",
        "movers_store",
        "movers_category",
    }  # every dataset except store_trend (trends keep all months) and the freshness ones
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
            if widget["name"] in ("kpi_return_rate", "kpi_discount_rate"):  # lower is better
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
