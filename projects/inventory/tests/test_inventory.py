"""Inventory-specific static checks: dashboard vs metric view, ABAC tags, job, dependencies."""

import importlib.util
import json
import re

import yaml
from platform_common.governance import REQUIRED_TAGS
from platform_common.metric_views import dimension_names, measure_names
from platform_common.tables import load_registry


def metric_view(project_dir):
    return yaml.safe_load(
        (project_dir / "src" / "metric_views" / "inventory_metrics.yaml").read_text(
            encoding="utf-8"
        )
    )


def dashboard(project_dir):
    path = project_dir / "dashboards" / "inventory_overview.lvdash.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_dashboard_fields_exist_in_the_metric_view(project_dir):
    spec = metric_view(project_dir)
    board = dashboard(project_dir)
    metric_sets = {d["name"] for d in board["datasets"] if "asset_name" in d}
    assert all(
        d["asset_name"] == "__CATALOG__.__GOLD_SCHEMA__.inventory_metrics"
        for d in board["datasets"]
        if "asset_name" in d
    )
    for page in board["pages"]:
        for item in page["layout"]:
            for query in item["widget"].get("queries", []):
                if query["query"]["datasetName"] not in metric_sets:
                    continue
                for field in query["query"]["fields"]:
                    expr = field["expression"]
                    measure = re.fullmatch(r"MEASURE\(`(\w+)`\)", expr)
                    if measure:
                        assert measure.group(1) in measure_names(spec), expr
                    else:
                        assert expr.strip("`") in dimension_names(spec), expr


def test_filters_are_page_level_and_month_leaves_current_stock_alone(project_dir):
    board = dashboard(project_dir)
    assert [p["pageType"] for p in board["pages"]] == ["PAGE_TYPE_CANVAS", "PAGE_TYPE_CANVAS"]
    widgets = {i["widget"]["name"]: i["widget"] for p in board["pages"] for i in p["layout"]}
    month = {q["query"]["datasetName"] for q in widgets["filter_month"]["queries"]}
    assert month == {"inv_period"}
    current = widgets["kpi_current_stock"]["queries"][0]["query"]["datasetName"]
    assert current == "inv_current"


def test_gold_region_and_cost_columns_carry_abac_tags(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    gold = next(t for t in registry.tables if t.name == "inventory_store_product_daily")
    (r_key, r_value) = next(k for k in REQUIRED_TAGS if k[0] == "row_scope")
    assert gold.column_tags["region"] == {r_key: r_value}
    assert gold.column_tags["stock_value"] == {"sensitivity": "confidential"}


def test_reads_only_its_own_bronze_and_the_declared_sales_tables(project_dir):
    allowed_sales = {"sales_stores", "sales_products"}
    for sql_file in (project_dir / "src" / "tables").rglob("*.sql"):
        refs = set(
            re.findall(r"\$\{\w+\}\.\$\{(\w+)\}\.(\w+)", sql_file.read_text(encoding="utf-8"))
        )
        for schema, table in refs:
            assert table.startswith("inventory_") or (
                schema == "silver_schema" and table in allowed_sales
            ), (sql_file.name, table)


def test_job_runs_after_sales_and_ends_with_the_reconciliation(project_dir):
    job = yaml.safe_load((project_dir / "resources" / "job.yml").read_text(encoding="utf-8"))
    job = job["resources"]["jobs"]["inventory_daily"]
    assert job["schedule"]["quartz_cron_expression"] == "0 30 6 * * ?"
    last = job["tasks"][-1]
    assert last["task_key"] == "quality_checks"
    assert last["spark_python_task"]["parameters"][0] == "quality-checks"
    path = project_dir / "src" / "jobs" / "entrypoint.py"
    spec = importlib.util.spec_from_file_location("inventory_entrypoint", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.PROJECT == "inventory" and "quality-checks" in module.EXTRA
