"""Finance-specific static checks: dashboard vs metric view, ABAC tags, job, dependencies."""

import importlib.util
import json
import re

import yaml
from platform_common.governance import REQUIRED_TAGS
from platform_common.metric_views import dimension_names, measure_names
from platform_common.tables import load_registry

CONFIDENTIAL = {
    "cogs",
    "gross_margin",
    "rent",
    "staff_cost",
    "utilities",
    "marketing",
    "opex",
    "operating_profit",
}


def metric_view(project_dir):
    path = project_dir / "src" / "metric_views" / "finance_metrics.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def dashboard(project_dir):
    path = project_dir / "dashboards" / "finance_overview.lvdash.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_dashboard_fields_exist_in_the_metric_view(project_dir):
    spec = metric_view(project_dir)
    board = dashboard(project_dir)
    metric_sets = {d["name"] for d in board["datasets"] if "asset_name" in d}
    assert metric_sets == {"fin_period", "fin_trend"}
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


def test_filters_are_page_level_and_trends_ignore_the_month(project_dir):
    board = dashboard(project_dir)
    assert all(p["pageType"] == "PAGE_TYPE_CANVAS" for p in board["pages"])
    widgets = {i["widget"]["name"]: i["widget"] for p in board["pages"] for i in p["layout"]}
    assert {q["query"]["datasetName"] for q in widgets["filter_month"]["queries"]} == {"fin_period"}
    trend = widgets["chart_sales_vs_budget"]["queries"][0]["query"]["datasetName"]
    assert trend == "fin_trend"


def test_costs_and_profit_are_confidential_and_region_is_filtered(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    gold = next(t for t in registry.tables if t.name == "finance_store_monthly")
    (r_key, r_value) = next(k for k in REQUIRED_TAGS if k[0] == "row_scope")
    assert gold.column_tags["region"] == {r_key: r_value}
    confidential = {c for c, tags in gold.column_tags.items() if tags.get("sensitivity")}
    assert confidential == CONFIDENTIAL
    # revenue and budget stay visible to every user with access to the region
    assert not {"net_sales", "budget_net_sales"} & set(gold.column_tags)


def test_reads_only_its_own_bronze_and_the_declared_sales_tables(project_dir):
    allowed = {("gold_schema", "sales_store_monthly")}
    for sql_file in (project_dir / "src" / "tables").rglob("*.sql"):
        text = sql_file.read_text(encoding="utf-8")
        for schema, table in re.findall(r"\$\{\w+\}\.\$\{(\w+)\}\.(\w+)", text):
            assert table.startswith("finance_") or (schema, table) in allowed, (
                sql_file.name,
                table,
            )


def test_job_runs_after_sales_and_ends_with_the_reconciliation(project_dir):
    job = yaml.safe_load((project_dir / "resources" / "job.yml").read_text(encoding="utf-8"))
    job = job["resources"]["jobs"]["finance_daily"]
    assert job["schedule"]["quartz_cron_expression"] == "0 45 6 * * ?"
    last = job["tasks"][-1]
    assert last["task_key"] == "quality_checks"
    assert last["spark_python_task"]["parameters"][0] == "quality-checks"
    path = project_dir / "src" / "jobs" / "entrypoint.py"
    spec = importlib.util.spec_from_file_location("finance_entrypoint", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.PROJECT == "finance" and "quality-checks" in module.EXTRA
