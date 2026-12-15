"""Finance-specific static checks: dashboard vs metric view, ABAC tags, job, dependencies."""

import importlib.util
import json
import re

import yaml
from platform_common.bundle import project_jobs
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
CONFIDENTIAL |= {  # phase 12.4: inventory loss lines (at cost) and the after-losses subtotals
    "shrink_cost",
    "damage_cost",
    "scrap_cost",
    "inventory_loss_cost",
    "gross_margin_after_losses",
    "operating_profit_after_losses",
}
CONFIDENTIAL |= {f"{c}_py" for c in CONFIDENTIAL}  # last-year values are just as confidential
COMPANY_CONFIDENTIAL = {
    "net_sales",
    "cogs",
    "gross_margin",
    "store_loss_cost",
    "opex",
    "store_operating_profit",
    "preopening_loss_cost",
    "dc_scrap_cost",
    "rafaksi_received",
    "company_operating_profit",
}
COMPANY_CONFIDENTIAL |= {f"{c}_py" for c in COMPANY_CONFIDENTIAL}


def metric_view(project_dir, name="finance_metrics"):
    path = project_dir / "src" / "metric_views" / f"{name}.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def entrypoint(project_dir):
    path = project_dir / "src" / "jobs" / "entrypoint.py"
    spec = importlib.util.spec_from_file_location("finance_entrypoint_checks", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def dashboard(project_dir):
    path = project_dir / "dashboards" / "finance_overview.lvdash.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_dashboard_fields_exist_in_the_metric_view(project_dir):
    store_spec = metric_view(project_dir)
    company_spec = metric_view(project_dir, "finance_company_metrics")
    board = dashboard(project_dir)
    assets = {d["name"]: d["asset_name"] for d in board["datasets"] if "asset_name" in d}
    assert set(assets) == {"fin_metrics", "fin_all_months", "fin_company", "fin_company_all"}
    specs = {
        name: company_spec if asset.endswith("finance_company_metrics") else store_spec
        for name, asset in assets.items()
    }
    assert {n for n, s in specs.items() if s is company_spec} == {"fin_company", "fin_company_all"}
    for page in board["pages"]:
        for item in page["layout"]:
            for query in item["widget"].get("queries", []):
                spec = specs.get(query["query"]["datasetName"])
                if spec is None:
                    continue
                for field in query["query"].get("fields", []):
                    expr = field["expression"]
                    measure = re.fullmatch(r"MEASURE\(`(\w+)`\)", expr)
                    if measure:
                        assert measure.group(1) in measure_names(spec), expr
                    else:
                        assert expr.strip("`") in dimension_names(spec), expr
    # SQL datasets (scorecards, movers) may only call measures of the view they read
    for dataset in board["datasets"]:
        sql = "".join(dataset.get("queryLines", []))
        spec = company_spec if "FROM finance_company_metrics" in sql else store_spec
        for measure in re.findall(r"MEASURE\((\w+)\)", sql):
            assert measure in measure_names(spec), (dataset["name"], measure)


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
    assert "fin_all_months" not in bound
    assert widgets["net_sales_trend"]["queries"][0]["query"]["datasetName"] == "fin_all_months"
    params = [e for e in month["spec"]["encodings"]["fields"] if "parameterName" in e]
    assert params and all(e["parameterName"] == "period" for e in params)


def test_costs_and_profit_are_confidential_and_region_is_filtered(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    gold = next(t for t in registry.tables if t.name == "fct_finance_store_month")
    (r_key, r_value) = next(k for k in REQUIRED_TAGS if k[0] == "row_scope")
    assert gold.column_tags["region"] == {r_key: r_value}
    confidential = {c for c, tags in gold.column_tags.items() if tags.get("sensitivity")}
    assert confidential == CONFIDENTIAL
    # revenue and budget stay visible to every user with access to the region
    assert not {"net_sales", "budget_net_sales"} & set(gold.column_tags)


def test_company_pnl_is_confidential_and_has_no_region(project_dir):
    """No store or region: nothing to row-filter, so every value is masked without cost access
    (a region-limited user must not read company-wide sales or profit)."""
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    gold = next(t for t in registry.tables if t.name == "fct_finance_company_month")
    assert "row_scope" not in {k for tags in gold.column_tags.values() for k in tags}
    confidential = {c for c, tags in gold.column_tags.items() if tags.get("sensitivity")}
    assert confidential == COMPANY_CONFIDENTIAL
    sql = (project_dir / "src/tables/gold/fct_finance_company_month.sql").read_text(
        encoding="utf-8"
    )
    assert "region" not in "\n".join(
        line for line in sql.splitlines() if not line.lstrip().startswith("--")
    )
    # rafaksi received matches a governance pattern, so the REQUIRED_TAGS guard covers it
    patterns = next(v for k, v in REQUIRED_TAGS.items() if k[0] == "sensitivity")
    assert "rafaksi_received%" in patterns


def test_reads_only_its_own_tables_and_the_declared_gold_facts(project_dir):
    """Other domains are read only through gold fct_* / dim_* - never their silver."""
    allowed = {
        ("gold_schema", "fct_sales_store_month"),
        ("gold_schema", "fct_store_ops_labour_location_day"),
        # phase 12.4: inventory losses, DC scrap and rafaksi received
        ("gold_schema", "fct_inventory_loss_day"),
        ("gold_schema", "fct_inventory_dc_stock_day"),
        ("gold_schema", "fct_merchandising_supplier_claim"),
    }
    for sql_file in (project_dir / "src" / "tables").rglob("*.sql"):
        text = sql_file.read_text(encoding="utf-8")
        for schema, table in re.findall(r"\$\{\w+\}\.\$\{(\w+)\}\.(\w+)", text):
            assert (
                table.startswith("finance_")
                or table.startswith("fct_finance_")
                or (
                    schema,
                    table,
                )
                in allowed
            ), (sql_file.name, table)


def test_job_runs_after_inventory_and_merchandising(project_dir):
    """The company P&L reads inventory and merchandising gold: finance must run last."""

    def minutes(project, job):
        cron = project_jobs(project_dir.parent / project)[job]["schedule"]["quartz_cron_expression"]
        _, minute, hour, *_ = cron.split()
        return int(hour) * 60 + int(minute)

    finance = minutes("finance", "finance_daily")
    assert minutes("inventory", "inventory_daily") < finance
    assert minutes("merchandising", "merchandising_daily") < finance


def test_loss_and_company_reconciliations(project_dir):
    checks = {c.name: c for c in entrypoint(project_dir).build_checks("prod", "silver", "gold")}
    assert {
        "store_losses_equal_inventory_gold",
        "dc_scrap_equals_inventory_gold",
        "rafaksi_received_equals_merchandising_claims",
        "company_totals_equal_store_pnl",
        "company_losses_equal_all_inventory_store_losses",
        "company_pnl_not_empty",
    } <= set(checks)
    assert (
        "`prod`.`gold`.`fct_inventory_loss_day`" in checks["store_losses_equal_inventory_gold"].sql
    )
    assert (
        "`prod`.`gold`.`fct_inventory_dc_stock_day`" in checks["dc_scrap_equals_inventory_gold"].sql
    )
    claims = checks["rafaksi_received_equals_merchandising_claims"]
    assert "fct_merchandising_supplier_claim" in claims.sql and "settled_month" in claims.sql
    for name in (
        "store_losses_equal_inventory_gold",
        "dc_scrap_equals_inventory_gold",
        "rafaksi_received_equals_merchandising_claims",
        "company_totals_equal_store_pnl",
        "company_losses_equal_all_inventory_store_losses",
    ):
        assert checks[name].evaluate([(0.0,)])[0] is True
        assert checks[name].evaluate([(5.0,)])[0] is False


def test_losses_are_not_in_cogs_and_gross_margin_keeps_its_meaning(project_dir):
    sql = (project_dir / "src/tables/gold/fct_finance_store_month.sql").read_text(encoding="utf-8")
    code = "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))
    assert "s.net_sales - s.cogs AS DECIMAL(16, 2)) AS gross_margin," in " ".join(code.split())
    assert "AS gross_margin_after_losses" in code and "AS operating_profit_after_losses" in code


def test_job_runs_after_sales_and_ends_with_the_reconciliation(project_dir):
    job = project_jobs(project_dir)["finance_daily"]
    assert job["schedule"]["quartz_cron_expression"] == "0 10 7 * * ?"
    last = job["tasks"][-1]
    assert last["task_key"] == "quality_checks"
    assert last["spark_python_task"]["parameters"][0] == "quality-checks"
    path = project_dir / "src" / "jobs" / "entrypoint.py"
    spec = importlib.util.spec_from_file_location("finance_entrypoint", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.PROJECT == "finance" and "quality-checks" in module.EXTRA


def test_no_reference_to_the_retired_sales_tables(project_dir):
    """Phase 2: silver.sales_* and the old gold tables are no longer read anywhere."""
    retired = re.compile(
        r"\bsales_(stores|products)\b|\bsales_store_monthly\b|\bfinance_store_monthly\b"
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


def test_staff_cost_comes_from_store_ops_and_booked_staff_rows_are_not_counted(project_dir):
    """Phase 7: STAFF rows of finance.store_expenses are excluded from the P&L (no double
    counting); staff cost is the store_ops labour cost, reconciled with the STAFF rows."""
    sql = (project_dir / "src/tables/gold/fct_finance_store_month.sql").read_text(encoding="utf-8")
    code = "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))
    assert "category <> 'STAFF'" in code
    assert "category = 'STAFF'" not in code
    assert "fct_store_ops_labour_location_day" in code
    checks = {c.name: c for c in entrypoint(project_dir).build_checks("prod", "silver", "gold")}
    assert {
        "opex_equals_booked_expenses_plus_labour",
        "staff_cost_equals_store_ops_labour_cost",
        "store_ops_labour_equals_source_staff_expense",
    } <= set(checks)
    source = checks["store_ops_labour_equals_source_staff_expense"].sql
    assert "category = 'STAFF'" in source and "FULL OUTER JOIN" in source
    assert "`prod`.`gold`.`fct_store_ops_labour_location_day`" in source
    assert "category <> 'STAFF'" in checks["opex_equals_booked_expenses_plus_labour"].sql


def test_job_runs_after_store_ops(project_dir):
    """finance reads store_ops gold: its schedule is later than store_ops' (06:20 UTC)."""
    store_ops = project_jobs(project_dir.parent / "store_ops")["store_ops_daily"]
    finance = project_jobs(project_dir)["finance_daily"]

    def minutes(job):
        _, minute, hour, *_ = job["schedule"]["quartz_cron_expression"].split()
        return int(hour) * 60 + int(minute)

    assert minutes(store_ops) < minutes(finance)
