"""Merchandising-specific static checks: dashboard vs metric views, ABAC tags, job, reads."""

import importlib.util
import json
import re

import yaml
from platform_common.bundle import project_jobs
from platform_common.governance import REQUIRED_TAGS
from platform_common.metric_views import dimension_names, load_definitions, measure_names
from platform_common.tables import load_registry

VIEWS = (
    "merchandising_metrics",
    "merchandising_promo_metrics",
    "merchandising_range_metrics",
    "merchandising_price_metrics",
    "merchandising_rafaksi_metrics",
    "merchandising_rafaksi_item_metrics",
    "merchandising_claim_metrics",
)


def metric_views(project_dir):
    return {
        d.name: yaml.safe_load(d.yaml_text)
        for d in load_definitions(project_dir / "src" / "metric_views")
    }


def dashboard(project_dir):
    path = project_dir / "dashboards" / "merchandising_overview.lvdash.json"
    return json.loads(path.read_text(encoding="utf-8"))


def entrypoint(project_dir):
    path = project_dir / "src" / "jobs" / "entrypoint.py"
    spec = importlib.util.spec_from_file_location("merchandising_entrypoint", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_seven_metric_views_are_published(project_dir):
    assert set(metric_views(project_dir)) == set(VIEWS)
    assert (project_dir / "src" / "metric_views" / "merchandising_data_coverage.sql").is_file()


def test_dashboard_fields_exist_in_the_metric_views(project_dir):
    views = metric_views(project_dir)
    board = dashboard(project_dir)
    by_dataset = {
        d["name"]: views[d["asset_name"].rsplit(".", 1)[-1]]
        for d in board["datasets"]
        if "asset_name" in d
    }
    assert set(by_dataset) == {
        "mer_metrics",
        "mer_trend",
        "mer_promo",
        "mer_promo_trend",
        "mer_range",
        "mer_range_trend",
        "mer_price",
        "mer_price_trend",
        "mer_rafaksi",
        "mer_rafaksi_trend",
        "mer_claim",
        "mer_claim_open",
    }
    for page in board["pages"]:
        for item in page["layout"]:
            for query in item["widget"].get("queries", []):
                spec = by_dataset.get(query["query"]["datasetName"])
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
        for view in VIEWS:
            if re.search(rf"FROM {view}\b", sql):
                for measure in re.findall(r"MEASURE\((\w+)\)", sql):
                    assert measure in measure_names(views[view]), (dataset["name"], measure)


def test_design_matches_the_sales_dashboard(project_dir, repo_root):
    sales = json.loads(
        (repo_root / "projects/sales/dashboards/sales_overview.lvdash.json").read_text(
            encoding="utf-8"
        )
    )
    board = dashboard(project_dir)
    assert board["uiSettings"] == sales["uiSettings"]
    # same page kinds as Sales (Sales may carry more canvas pages)
    assert {p["pageType"] for p in board["pages"]} <= {p["pageType"] for p in sales["pages"]}
    # business dashboards use the global Filters page, never page-level filters
    assert board["pages"][-1]["pageType"] == "PAGE_TYPE_GLOBAL_FILTERS"
    assert board["pages"][-2]["name"] == "about"
    widgets = {i["widget"]["name"]: i["widget"] for p in board["pages"] for i in p["layout"]}
    for page in board["pages"][:3]:
        kpis = [i for i in page["layout"] if i["widget"]["name"].startswith("kpi_")]
        assert len(kpis) == 6, page["name"]  # a row of six cards, as on Sales
        for item in kpis:
            target = item["widget"]["spec"]["encodings"]["target"]
            assert target["displayName"] == "LY", item["widget"]["name"]
            assert item["position"]["width"] == 2 and item["position"]["height"] == 4
    assert {"about_how_to_read", "about_lineage", "about_owner", "data_status_table"} <= set(
        widgets
    )


def test_month_filter_leaves_trends_alone(project_dir):
    board = dashboard(project_dir)
    widgets = {i["widget"]["name"]: i["widget"] for p in board["pages"] for i in p["layout"]}
    month = widgets["filter_month"]
    bound = {q["query"]["datasetName"] for q in month["queries"]}
    assert not {d for d in bound if d.endswith("_trend")}
    params = [e for e in month["spec"]["encodings"]["fields"] if "parameterName" in e]
    assert params and all(e["parameterName"] == "period" for e in params)
    # price changes belong to the whole chain: no region or store filter on them
    for name in ("filter_region", "filter_store"):
        datasets = {q["query"]["datasetName"] for q in widgets[name]["queries"]}
        assert not {d for d in datasets if d.startswith("mer_price")}, name


def test_gold_tags_and_prior_year(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    gold = {t.name: t for t in registry.tables if t.layer == "gold"}
    assert set(gold) == {
        "fct_merchandising_sales_day",
        "fct_merchandising_promo_product_day",
        "fct_merchandising_price_change",
        "fct_merchandising_assortment_month",
        "fct_merchandising_rafaksi_item",
        "fct_merchandising_rafaksi_month",
        "fct_merchandising_supplier_claim",
    }
    (r_key, r_value) = next(k for k in REQUIRED_TAGS if k[0] == "row_scope")
    for name in (
        "fct_merchandising_sales_day",
        "fct_merchandising_promo_product_day",
        "fct_merchandising_assortment_month",
    ):
        assert gold[name].column_tags["region"] == {r_key: r_value}
    # the price list has no store, so no region to filter on
    assert not gold["fct_merchandising_price_change"].column_tags
    sales = gold["fct_merchandising_sales_day"]
    py = set(sales.prior_year.columns)
    for column in ("cogs", "stock_value", "markdown_amount", "promo_funding"):
        assert sales.column_tags[column] == {"sensitivity": "confidential"}
        assert sales.column_tags[f"{column}_py"] == {"sensitivity": "confidential"}
        assert column in py
    assert gold["fct_merchandising_promo_product_day"].column_tags["promo_funding"] == {
        "sensitivity": "confidential"
    }


def test_promo_fact_keeps_the_forecast_baseline_slot(project_dir):
    """Phase 9 fills forecast_baseline_units; the metric view already prefers it."""
    sql = (project_dir / "src/tables/gold/fct_merchandising_promo_product_day.sql").read_text(
        "utf-8"
    )
    assert "AS forecast_baseline_units" in sql
    view = (project_dir / "src/metric_views/merchandising_promo_metrics.yaml").read_text("utf-8")
    assert "COALESCE(forecast_baseline_units, baseline_units)" in view


def test_reads_only_its_own_tables_and_declared_gold_neighbours(project_dir):
    """Other domains are read only through declared gold facts and dimensions, never through
    another project's silver tables (sales gold has the product grain since phase 8)."""
    allowed = {
        ("gold_schema", "dim_store"),
        ("gold_schema", "dim_product"),
        ("gold_schema", "dim_brand"),
        ("gold_schema", "dim_supplier"),
        ("gold_schema", "fct_inventory_stock_day"),
        ("gold_schema", "fct_sales_product_day"),
    }
    for sql_file in (project_dir / "src" / "tables").rglob("*.sql"):
        refs = set(
            re.findall(r"\$\{\w+\}\.\$\{(\w+)\}\.(\w+)", sql_file.read_text(encoding="utf-8"))
        )
        for schema, table in refs:
            assert (
                table.startswith(("merchandising_", "fct_merchandising_"))
                or (
                    schema,
                    table,
                )
                in allowed
            ), (sql_file.name, table)
            if table.startswith("merchandising_"):
                assert schema in ("bronze_schema", "silver_schema")


def test_sales_measures_follow_the_sales_definitions(project_dir):
    """gross margin = net sales - cogs after returns, as in the sales project; the sales-day
    fact reads the sales gold fact and keeps no hand-computed copy of the sales measures."""
    view = metric_views(project_dir)["merchandising_metrics"]
    measures = {m["name"]: m["expr"] for m in view["measures"]}
    assert measures["net_sales"] == "SUM(net_sales)"
    assert measures["cogs"] == "SUM(cogs)"
    assert measures["gross_margin"] == "MEASURE(net_sales) - MEASURE(cogs)"
    assert "net_sales_sold" not in measures
    sql = (project_dir / "src/tables/gold/fct_merchandising_sales_day.sql").read_text("utf-8")
    assert "fct_sales_product_day" in sql and "SUM(" not in sql
    assert "sales_transaction_lines" not in sql


def test_a_measure_lives_in_one_view_of_the_project(project_dir):
    seen: dict[str, str] = {}
    for name, spec in metric_views(project_dir).items():
        for measure in measure_names(spec):
            if measure.endswith(("_py", "_yoy", "_yoy_pts")):
                continue
            assert measure not in seen, (measure, seen.get(measure), name)
            seen[measure] = name


def test_job_runs_after_sales_and_inventory_and_ends_with_the_reconciliation(project_dir):
    job = project_jobs(project_dir)["merchandising_daily"]
    # sales_daily 06:00, inventory_daily 06:30, finance_daily 06:45, merchandising 06:50
    assert job["schedule"]["quartz_cron_expression"] == "0 50 6 * * ?"
    last = job["tasks"][-1]
    assert last["task_key"] == "quality_checks"
    assert last["spark_python_task"]["parameters"][0] == "quality-checks"
    module = entrypoint(project_dir)
    assert module.PROJECT == "merchandising" and "quality-checks" in module.EXTRA


def test_quality_checks_fail_on_empty_facts_and_reconcile_to_sales_gold(project_dir):
    checks = {
        c.name: c for c in entrypoint(project_dir).merchandising_checks("dev", "silver", "gold")
    }
    for name in (
        "sales_day_not_empty",
        "promo_days_not_empty",
        "price_changes_not_empty",
        "assortment_not_empty",
    ):
        assert checks[name].evaluate([(0,)])[0] is False
        assert checks[name].evaluate([(5,)])[0] is True
    for name in (
        "sales_measures_equal_sales_gold",
        "promo_sales_equal_sales_gold",
        "promo_fact_equals_promo_sales",
    ):
        check = checks[name]
        assert "`dev`.`gold`.`fct_sales_product_day`" in check.sql
        assert "silver" not in check.sql.replace("`dev`.`silver`.", "")
        assert "sales_transaction_lines" not in check.sql
        assert check.evaluate([(0.0,)])[0] is True
        assert check.evaluate([(12.5,)])[0] is False
    promo = checks["promo_sales_equal_sales_gold"]
    assert "`dev`.`gold`.`fct_merchandising_sales_day`" in promo.sql
    assert "promo_gross_sales - promo_discounts" in promo.sql
    assert "SUM(cogs)" in checks["sales_measures_equal_sales_gold"].sql


RAFAKSI_AMOUNTS = (
    "entitlement_amount",
    "online_entitlement_amount",
    "adjustment_amount",
    "due_entitlement_amount",
    "claimed_amount",
    "approved_amount",
    "rejected_amount",
    "settled_amount",
    "unclaimed_amount",
    "outstanding_amount",
    "short_paid_amount",
)


def test_rafaksi_amounts_are_confidential_and_have_no_region(project_dir):
    """Every rafaksi money column is masked (also last year); counts and days stay visible."""
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    gold = {t.name: t for t in registry.tables if t.layer == "gold"}
    confidential = {"sensitivity": "confidential"}
    for name in ("fct_merchandising_rafaksi_item", "fct_merchandising_rafaksi_month"):
        for column in RAFAKSI_AMOUNTS:
            assert gold[name].column_tags[column] == confidential, (name, column)
        assert "region" not in gold[name].column_tags  # supplier level, no store
    month = gold["fct_merchandising_rafaksi_month"]
    for column in month.prior_year.columns:
        if column in RAFAKSI_AMOUNTS:
            assert month.column_tags[f"{column}_py"] == confidential, column
    claim = gold["fct_merchandising_supplier_claim"].column_tags
    for column in ("claimed_amount", "approved_amount", "settled_amount", "outstanding_amount"):
        assert claim[column] == confidential
    assert not {c for c in claim if "count" in c or "days" in c}


def test_rafaksi_amount_names_are_covered_by_the_required_tag_patterns():
    """The ABAC guard fails a build when one of these money columns is left untagged."""
    patterns = [p.strip("%") for p in REQUIRED_TAGS[("sensitivity", "confidential")]]
    for column in RAFAKSI_AMOUNTS:
        assert any(p and p in column for p in patterns), column


def test_promo_entitlement_reuses_the_promo_funding_and_consignment_gets_no_markdown(project_dir):
    sql = (project_dir / "src/tables/gold/fct_merchandising_rafaksi_item.sql").read_text("utf-8")
    assert "SUM(d.promo_funding)" in sql and "fct_merchandising_promo_product_day" in sql
    assert "'CONSIGNMENT'" in sql and "pt.product_id IS NULL" in sql
    assert "support_pct" in sql and "claim_type = 'MARKDOWN'" in sql


def _quoted(text):
    return set(re.findall(r"'([A-Z_]+)'", text))


def test_silver_keeps_every_claim_value_the_quality_rules_accept(project_dir):
    """The silver drop rules and the bronze DQ lists must name the same claim types, statuses,
    settlement methods, reject reasons and purchase types: a value missing from a drop rule would
    quarantine real claims."""
    tables = yaml.safe_load((project_dir / "src/tables/tables.yml").read_text("utf-8"))["tables"]
    dq = yaml.safe_load((project_dir / "src/quality/dq_checks.yml").read_text("utf-8"))["tables"]
    pairs = [
        ("merchandising_supplier_claims", "known_claim_type", "valid_claim_type"),
        ("merchandising_supplier_claims", "known_status", "valid_status"),
        ("merchandising_supplier_claims", "known_settlement_method", "valid_settlement_method"),
        ("merchandising_supplier_claims", "known_reject_reason", "valid_reject_reason"),
        ("merchandising_product_terms", "known_purchase_type", "valid_purchase_type"),
    ]
    for table, drop_rule, dq_name in pairs:
        kept = _quoted(next(t for t in tables if t["name"] == table)["expect_or_drop"][drop_rule])
        accepted = _quoted(
            next(
                c["check"]["arguments"]["expression"]
                for t in dq
                if t["table"] == table and t["layer"] == "bronze"
                for c in t["checks"]
                if c["name"] == dq_name
            )
        )
        assert kept and kept == accepted, (table, drop_rule)


def test_rafaksi_checks_reconcile_gold_with_silver_and_the_promo_funding(project_dir):
    checks = {
        c.name: c for c in entrypoint(project_dir).merchandising_checks("dev", "silver", "gold")
    }
    for name in ("rafaksi_items_not_empty", "supplier_claims_not_empty"):
        assert checks[name].evaluate([(0,)])[0] is False
    claims = checks["rafaksi_claims_equal_silver"]
    assert "`dev`.`silver`.`merchandising_supplier_claims`" in claims.sql
    for column in ("claimed_amount", "approved_amount", "settled_amount"):
        assert f"SUM({column})" in claims.sql
    funding = checks["rafaksi_promo_entitlement_includes_promo_funding"]
    assert "SUM(promo_funding)" in funding.sql
    assert "`dev`.`gold`.`fct_merchandising_promo_product_day`" in funding.sql
    adjustment = checks["rafaksi_promo_adjustment_equals_sales_gold"]
    assert "`dev`.`gold`.`fct_sales_product_day`" in adjustment.sql
    for name in (
        "rafaksi_claims_equal_silver",
        "rafaksi_claim_fact_equals_silver",
        "rafaksi_promo_entitlement_includes_promo_funding",
        "rafaksi_promo_adjustment_equals_sales_gold",
    ):
        assert checks[name].evaluate([(0.0,)])[0] is True
        assert checks[name].evaluate([(3.5,)])[0] is False


def test_rafaksi_page_has_six_cards_and_reads_declared_datasets(project_dir):
    board = dashboard(project_dir)
    page = next(p for p in board["pages"] if p["name"] == "rafaksi")
    cards = [i["widget"]["name"] for i in page["layout"] if i["widget"]["name"].startswith("kpi_")]
    assert len(cards) == 6
    datasets = {d["name"] for d in board["datasets"]}
    for item in page["layout"]:
        for query in item["widget"].get("queries", []):
            assert query["query"]["datasetName"] in datasets
