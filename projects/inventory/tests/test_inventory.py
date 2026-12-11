"""Inventory-specific static checks: dashboard vs metric view, ABAC tags, job, dependencies."""

import importlib.util
import json
import re

import yaml
from platform_common.bundle import project_jobs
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
    assert metric_sets == {"inv_metrics", "inv_all_months", "inv_current"}
    for page in board["pages"]:
        for item in page["layout"]:
            for query in item["widget"].get("queries", []):
                if query["query"]["datasetName"] not in metric_sets:
                    continue
                for field in query["query"].get("fields", []):
                    expr = field["expression"]
                    measure = re.fullmatch(r"MEASURE\(`(\w+)`\)", expr)
                    if measure:
                        assert measure.group(1) in measure_names(spec), expr
                    else:
                        assert expr.strip("`") in dimension_names(spec), expr
    # SQL datasets (scorecards, movers) may only call measures that exist
    for dataset in board["datasets"]:
        for measure in re.findall(r"MEASURE\((\w+)\)", "".join(dataset.get("queryLines", []))):
            assert measure in measure_names(spec), (dataset["name"], measure)


def test_design_matches_the_sales_dashboard(project_dir, repo_root):
    sales = json.loads(
        (repo_root / "projects/sales/dashboards/sales_overview.lvdash.json").read_text(
            encoding="utf-8"
        )
    )
    board = dashboard(project_dir)
    assert board["uiSettings"] == sales["uiSettings"]
    assert [p["pageType"] for p in board["pages"]] == [p["pageType"] for p in sales["pages"]]
    assert board["pages"][-2]["name"] == "about"
    widgets = {i["widget"]["name"]: i["widget"] for p in board["pages"] for i in p["layout"]}
    for page in board["pages"][:2]:
        kpis = [i for i in page["layout"] if i["widget"]["name"].startswith("kpi_")]
        assert len(kpis) == 6, page["name"]  # a row of six cards, as on Sales
        for item in kpis:
            target = item["widget"]["spec"]["encodings"]["target"]
            assert target["displayName"] in ("LY", "Budget"), item["widget"]["name"]
            assert item["position"]["width"] == 2 and item["position"]["height"] == 4
    assert {"about_how_to_read", "about_lineage", "about_owner", "data_status_table"} <= set(
        widgets
    )


def test_month_filter_leaves_trends_alone(project_dir):
    board = dashboard(project_dir)
    widgets = {i["widget"]["name"]: i["widget"] for p in board["pages"] for i in p["layout"]}
    month = widgets["filter_month"]
    bound = {q["query"]["datasetName"] for q in month["queries"]}
    assert "inv_all_months" not in bound and "inv_current" not in bound
    assert widgets["kpi_stock_on_hand"]["queries"][0]["query"]["datasetName"] == "inv_current"
    # stock on hand is the latest day: month status must not filter it either
    status = {q["query"]["datasetName"] for q in widgets["filter_month_status"]["queries"]}
    assert "inv_current" not in status
    params = [e for e in month["spec"]["encodings"]["fields"] if "parameterName" in e]
    assert params and all(e["parameterName"] == "period" for e in params)


def test_gold_region_and_cost_columns_carry_abac_tags(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    gold = next(t for t in registry.tables if t.name == "fct_inventory_stock_day")
    (r_key, r_value) = next(k for k in REQUIRED_TAGS if k[0] == "row_scope")
    assert gold.column_tags["region"] == {r_key: r_value}
    assert gold.column_tags["stock_value"] == {"sensitivity": "confidential"}


def test_reads_only_its_own_tables_and_core_dimensions(project_dir):
    """Other domains are read only through gold dim_* (core) - never their silver."""
    allowed = {
        ("gold_schema", "dim_store"),
        ("gold_schema", "dim_product"),
        ("gold_schema", "dim_dc"),
    }
    for sql_file in (project_dir / "src" / "tables").rglob("*.sql"):
        refs = set(
            re.findall(r"\$\{\w+\}\.\$\{(\w+)\}\.(\w+)", sql_file.read_text(encoding="utf-8"))
        )
        for schema, table in refs:
            assert table.startswith("inventory_") or (schema, table) in allowed, (
                sql_file.name,
                table,
            )


def test_no_reference_to_the_retired_sales_tables(project_dir):
    """Phase 2: silver.sales_* and the old gold tables are no longer read anywhere."""
    retired = re.compile(
        r"\bsales_(stores|products)\b|\bsales_store_monthly\b|\binventory_store_product_daily\b"
    )
    files = [*project_dir.joinpath("src").rglob("*"), *project_dir.joinpath("dashboards").glob("*")]
    for path in files:
        if path.is_file() and path.suffix in {".sql", ".yml", ".yaml", ".py", ".json"}:
            text = "\n".join(
                line
                for line in path.read_text(encoding="utf-8").splitlines()
                if not line.lstrip().startswith("#")
                and "type: table}" not in line  # the retire: list names them to drop them
                and "type: view}" not in line
            )
            assert not retired.search(text), path


def test_job_runs_after_sales_and_ends_with_the_reconciliation(project_dir):
    job = project_jobs(project_dir)["inventory_daily"]
    assert job["schedule"]["quartz_cron_expression"] == "0 30 6 * * ?"
    last = job["tasks"][-1]
    assert last["task_key"] == "quality_checks"
    assert last["spark_python_task"]["parameters"][0] == "quality-checks"
    path = project_dir / "src" / "jobs" / "entrypoint.py"
    spec = importlib.util.spec_from_file_location("inventory_entrypoint", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.PROJECT == "inventory" and "quality-checks" in module.EXTRA
