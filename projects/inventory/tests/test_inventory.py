"""Inventory-specific static checks: dashboard vs metric view, ABAC tags, job, dependencies."""

import importlib.util
import json
import re

import yaml
from platform_common.bundle import project_jobs
from platform_common.governance import REQUIRED_TAGS
from platform_common.metric_views import dimension_names, measure_names
from platform_common.tables import load_registry


def metric_view(project_dir, name="inventory_metrics"):
    path = project_dir / "src" / "metric_views" / f"{name}.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def dashboard(project_dir):
    path = project_dir / "dashboards" / "inventory_overview.lvdash.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_dashboard_fields_exist_in_the_metric_view(project_dir):
    board = dashboard(project_dir)
    view_of = {
        d["name"]: d["asset_name"].rsplit(".", 1)[1] for d in board["datasets"] if "asset_name" in d
    }
    specs = {name: metric_view(project_dir, name) for name in set(view_of.values())}
    assert set(specs) == {"inventory_metrics", "inventory_loss_metrics"}
    metric_sets = set(view_of)
    assert metric_sets == {
        "inv_metrics",
        "inv_all_months",
        "inv_current",
        "loss_metrics",
        "loss_trend",
    }
    for page in board["pages"]:
        for item in page["layout"]:
            for query in item["widget"].get("queries", []):
                if query["query"]["datasetName"] not in metric_sets:
                    continue
                spec = specs[view_of[query["query"]["datasetName"]]]
                for field in query["query"].get("fields", []):
                    expr = field["expression"]
                    measure = re.fullmatch(r"MEASURE\(`(\w+)`\)", expr)
                    if measure:
                        assert measure.group(1) in measure_names(spec), expr
                    else:
                        assert expr.strip("`") in dimension_names(spec), expr
    # SQL datasets (scorecards, movers) may only call measures that exist
    for dataset in board["datasets"]:
        sql = "".join(dataset.get("queryLines", []))
        for measure in re.findall(r"MEASURE\((\w+)\)", sql):
            view = (
                "inventory_loss_metrics" if "inventory_loss_metrics" in sql else "inventory_metrics"
            )
            assert measure in measure_names(specs[view]), (dataset["name"], measure)


def test_design_matches_the_sales_dashboard(project_dir, repo_root):
    sales = json.loads(
        (repo_root / "projects/sales/dashboards/sales_overview.lvdash.json").read_text(
            encoding="utf-8"
        )
    )
    board = dashboard(project_dir)
    assert board["uiSettings"] == sales["uiSettings"]
    types = [p["pageType"] for p in board["pages"]]  # canvas pages, then the filters page
    assert types[-1] == sales["pages"][-1]["pageType"]
    assert set(types[:-1]) == {sales["pages"][0]["pageType"]}
    assert board["pages"][-2]["name"] == "about"
    widgets = {i["widget"]["name"]: i["widget"] for p in board["pages"] for i in p["layout"]}
    for page in board["pages"][:3]:  # stock, products, loss prevention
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
        # phase 8: the loss fact sits on the stock-day calendar and reads sales' product day
        ("gold_schema", "fct_inventory_stock_day"),
        ("gold_schema", "fct_sales_product_day"),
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


# ------------------------------------------------------------------ phase 8: loss prevention


def test_loss_fact_has_abac_tags_and_last_year_columns(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    fact = next(t for t in registry.tables if t.name == "fct_inventory_loss_day")
    (r_key, r_value) = next(k for k in REQUIRED_TAGS if k[0] == "row_scope")
    assert fact.column_tags["region"] == {r_key: r_value}
    costs = {c for c in fact.column_tags if c.endswith("_cost") or c.endswith("_cost_py")}
    assert costs == {
        "shrink_cost",
        "damage_cost",
        "scrap_cost",
        "count_adj_cost",
        "shrink_cost_py",
        "damage_cost_py",
        "scrap_cost_py",
        "count_adj_cost_py",
    }
    assert all(fact.column_tags[c] == {"sensitivity": "confidential"} for c in costs)
    # every cost column the fact selects is tagged, with its last-year twin
    sql = (registry.base_dir / fact.sql).read_text(encoding="utf-8")
    selected = set(re.findall(r"AS (\w+_cost)\b", sql))
    assert selected == {c for c in costs if not c.endswith("_py")}
    assert fact.prior_year and set(selected) <= set(fact.prior_year.columns)
    assert fact.prior_year.offset == "364 days"  # same weekday: weekly counts line up


def test_loss_sources_are_ingested_and_built(project_dir):
    from platform_common.ingestion import load_sources

    sources = load_sources(project_dir / "src" / "ingestion" / "sources.yml")
    assert {"stock_counts", "lost_sales"} <= {t.source for t in sources.tables}
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    names = [t.name for t in registry.tables]
    assert {"inventory_stock_counts", "inventory_lost_sales", "fct_inventory_loss_day"} <= set(
        names
    )
    # the fact reads the silver tables and the stock-day fact, so they are built before it
    last = names.index("fct_inventory_loss_day")
    for table in ("inventory_stock_counts", "inventory_lost_sales", "fct_inventory_stock_day"):
        assert names.index(table) < last


def test_loss_metric_view_measures_have_last_year(project_dir):
    spec = metric_view(project_dir, "inventory_loss_metrics")
    measures = measure_names(spec)
    for kpi in (
        "shrinkage_pct",
        "shrinkage",
        "count_accuracy",
        "lost_sales",
        "lost_sales_pct",
        "availability_rate",
    ):
        assert {kpi, f"{kpi}_py"} <= measures, kpi
    assert "shrinkage_pct_yoy_pts" in measures and "shrinkage_yoy" in measures


def test_loss_reconciliation_checks_are_built_for_the_target_catalog(project_dir):
    spec = importlib.util.spec_from_file_location(
        "inventory_entrypoint_loss", project_dir / "src" / "jobs" / "entrypoint.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    checks = module.loss_checks("prod", "silver", "gold")
    assert len({c.name for c in checks}) == len(checks)
    sql = "\n".join(c.sql for c in checks)
    assert "`prod`.`gold`.`fct_inventory_loss_day`" in sql
    assert "`prod`.`silver`.`inventory_lost_sales`" in sql
    assert "`prod`.`silver`.`inventory_stock_counts`" in sql
    assert "dev" not in sql


def test_silver_keeps_every_movement_type_the_quality_rules_accept(project_dir):
    """The silver drop rule and the bronze DQ list must name the same movement types: a type
    missing from the drop rule is quarantined and the stock running sum goes wrong."""
    tables = yaml.safe_load((project_dir / "src" / "tables" / "tables.yml").read_text("utf-8"))
    rule = next(
        t["expect_or_drop"]["known_movement_type"]
        for t in tables["tables"]
        if t["name"] == "inventory_stock_movements"
    )
    kept = set(re.findall(r"'([A-Z_]+)'", rule))
    dq = yaml.safe_load((project_dir / "src" / "quality" / "dq_checks.yml").read_text("utf-8"))
    accepted = {
        v.strip("'")
        for t in dq["tables"]
        if t["table"] == "inventory_stock_movements" and t["layer"] == "bronze"
        for c in t["checks"]
        if c["name"] == "valid_movement_type"
        for v in c["check"]["arguments"]["allowed"]
    }
    assert accepted and kept == accepted
