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
    "merchandising_product_metrics",
    "merchandising_category_metrics",
    "merchandising_competitor_metrics",
    "merchandising_vendor_metrics",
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


def test_eleven_metric_views_are_published(project_dir):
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
        "mpd_metrics",
        "mpd_trend",
        "mcat_metrics",
        "mcat_trend",
        "mcmp_metrics",
        "mcmp_trend",
        "mven_metrics",
        "mven_trend",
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
        "fct_merchandising_product_month",
        "fct_merchandising_category_month",
        "fct_merchandising_competitor_week",
        "fct_merchandising_vendor_month",
    }
    (r_key, r_value) = next(k for k in REQUIRED_TAGS if k[0] == "row_scope")
    for name in (
        "fct_merchandising_sales_day",
        "fct_merchandising_promo_product_day",
        "fct_merchandising_assortment_month",
    ):
        assert gold[name].column_tags["region"] in ({r_key: r_value}, {r_key: "store_region"})
    # the price list has no store, so no region to filter on; only markdown cogs is masked
    assert gold["fct_merchandising_price_change"].column_tags == {
        "markdown_cogs": {"sensitivity": "confidential"}
    }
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
    # the promo ROI uses the same baseline as the uplift
    assert "COALESCE(r.forecast_baseline_units, r.baseline_units)" in sql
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
        # phase 13.4: purchase-order lines (open-to-buy commitments, vendor delivery)
        ("gold_schema", "fct_scm_inbound_day"),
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
    # sales_daily 06:00, inventory_daily 06:30, merchandising 06:50, finance_daily 07:10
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


# ---------------------------------------------------------- phase 13.4: planning, ABC, back margin

NEW_FACTS = (
    "fct_merchandising_product_month",
    "fct_merchandising_category_month",
    "fct_merchandising_competitor_week",
    "fct_merchandising_vendor_month",
)
NEW_MONEY = {
    "fct_merchandising_product_month": ("cogs", "markdown_amount", "stock_value_avg"),
    "fct_merchandising_category_month": ("otb_budget_cost", "committed_cost", "received_cost"),
    "fct_merchandising_vendor_month": (
        "cogs",
        "stock_value_avg",
        "due_entitlement_amount",
        "claimed_amount",
        "settled_amount",
        "listing_fee_amount",
        "display_fee_amount",
        "volume_rebate_amount",
        "income_amount",
        "income_settled_amount",
        "back_margin_amount",
        "rebate_threshold",
    ),
}


def test_new_sources_are_ingested_and_built_before_the_facts(project_dir):
    from platform_common.ingestion import load_sources

    sources = load_sources(project_dir / "src" / "ingestion" / "sources.yml")
    by_source = {t.source: t for t in sources.tables}
    assert by_source["competitor_prices"].load == "append"
    assert by_source["competitor_prices"].keys == ("price_week", "product_id", "competitor")
    assert by_source["otb_plan"].keys == ("category", "plan_month")
    assert by_source["supplier_terms"].keys == ("supplier_id", "year")
    assert by_source["supplier_income"].keys == ("income_id",)
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    names = [t.name for t in registry.tables]
    for silver in (
        "merchandising_competitor_prices",
        "merchandising_otb_plan",
        "merchandising_supplier_terms",
        "merchandising_supplier_income",
    ):
        assert any(t.target == silver for t in sources.tables)
        for fact in NEW_FACTS:
            assert names.index(silver) < names.index(fact)
    # the facts read each other, so their order matters
    assert names.index("fct_merchandising_sales_day") < names.index(NEW_FACTS[0])
    assert names.index(NEW_FACTS[0]) < names.index("fct_merchandising_competitor_week")
    assert names.index("fct_merchandising_rafaksi_month") < names.index(
        "fct_merchandising_vendor_month"
    )
    assert names.index(NEW_FACTS[0]) < names.index("fct_merchandising_vendor_month")


def test_new_silver_drop_rules_match_the_bronze_quality_lists(project_dir):
    tables = yaml.safe_load((project_dir / "src/tables/tables.yml").read_text("utf-8"))["tables"]
    dq = yaml.safe_load((project_dir / "src/quality/dq_checks.yml").read_text("utf-8"))["tables"]
    quoted = lambda text: set(re.findall(r"'([A-Za-z_ ]+)'", text))  # noqa: E731
    pairs = [
        ("merchandising_competitor_prices", "known_competitor", "valid_competitor"),
        ("merchandising_supplier_income", "known_income_type", "valid_income_type"),
        ("merchandising_supplier_income", "known_status", "valid_status"),
        ("merchandising_supplier_income", "known_settlement_method", "valid_settlement_method"),
    ]
    for table, drop_rule, dq_name in pairs:
        kept = quoted(next(t for t in tables if t["name"] == table)["expect_or_drop"][drop_rule])
        accepted = quoted(
            next(
                c["check"]["arguments"]["expression"]
                for t in dq
                if t["table"] == table and t["layer"] == "bronze"
                for c in t["checks"]
                if c["name"] == dq_name
            )
        )
        assert kept and kept == accepted, (table, drop_rule)


def test_new_money_columns_are_confidential_also_last_year(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    gold = {t.name: t for t in registry.tables if t.layer == "gold"}
    confidential = {"sensitivity": "confidential"}
    for name, columns in NEW_MONEY.items():
        for column in columns:
            assert gold[name].column_tags[column] == confidential, (name, column)
            if gold[name].prior_year and column in gold[name].prior_year.columns:
                assert gold[name].column_tags[f"{column}_py"] == confidential, (name, column)
    promo = gold["fct_merchandising_promo_product_day"].column_tags
    for column in ("cogs", "incremental_margin", "baselined_promo_cost"):
        assert promo[column] == confidential
    # chain-level facts have no store, so no region row filter; ratios and counts stay visible
    for name in NEW_FACTS:
        assert "region" not in gold[name].column_tags
    assert "agreed_rebate_pct" not in gold["fct_merchandising_vendor_month"].column_tags
    assert "ledger_units_sold" not in gold["fct_merchandising_product_month"].column_tags


def test_new_money_names_are_covered_by_the_required_tag_patterns():
    patterns = [p.strip("%") for p in REQUIRED_TAGS[("sensitivity", "confidential")]]
    for columns in NEW_MONEY.values():
        for column in columns:
            assert any(p and p in column for p in patterns), column
    for column in ("incremental_margin", "baselined_promo_cost", "markdown_cogs"):
        assert any(p and p in column for p in patterns), column


def test_back_margin_is_income_plus_settled_rafaksi_without_overlap(project_dir):
    sql = (project_dir / "src/tables/gold/fct_merchandising_vendor_month.sql").read_text("utf-8")
    assert "COALESCE(i.income_amount, 0) + COALESCE(r.settled_amount, 0)" in sql
    assert "fct_merchandising_rafaksi_month" in sql  # rafaksi is read, never re-derived
    # supplier income carries only its own three types, never claims
    assert "merchandising_supplier_claims" not in sql
    views = metric_views(project_dir)
    measures = {m["name"]: m["expr"] for m in views["merchandising_vendor_metrics"]["measures"]}
    assert measures["vendor_back_margin"] == "SUM(back_margin_amount)"


def test_abc_uses_the_80_95_pareto_cut_offs(project_dir):
    sql = (project_dir / "src/tables/gold/fct_merchandising_product_month.sql").read_text("utf-8")
    assert "* 100 < 80 * r.sales_total THEN 'A'" in sql
    assert "* 100 < 95 * r.sales_total THEN 'B'" in sql
    # the KVI flag of the competitor index is ABC class A
    kvi = (project_dir / "src/tables/gold/fct_merchandising_competitor_week.sql").read_text("utf-8")
    assert "pm.abc_class = 'A'" in kvi


def test_new_checks_reconcile_with_their_sources(project_dir):
    checks = {
        c.name: c for c in entrypoint(project_dir).merchandising_checks("dev", "silver", "gold")
    }
    for name in (
        "product_months_not_empty",
        "vendor_months_not_empty",
        "category_months_not_empty",
        "competitor_weeks_not_empty",
    ):
        assert checks[name].evaluate([(0,)])[0] is False
        assert checks[name].evaluate([(7,)])[0] is True
    assert (
        "`dev`.`gold`.`fct_merchandising_sales_day`" in checks["product_month_equals_sales_day"].sql
    )
    assert "`dev`.`gold`.`fct_scm_inbound_day`" in checks["vendor_delivery_equals_scm_gold"].sql
    back = checks["vendor_back_margin_equals_income_plus_rafaksi"]
    assert "`dev`.`silver`.`merchandising_supplier_income`" in back.sql
    assert "`dev`.`gold`.`fct_merchandising_rafaksi_month`" in back.sql
    assert "`dev`.`silver`.`merchandising_otb_plan`" in checks["otb_budget_equals_plan"].sql
    for name in (
        "product_month_equals_sales_day",
        "vendor_sales_equal_product_month",
        "vendor_delivery_equals_scm_gold",
        "vendor_back_margin_equals_income_plus_rafaksi",
        "otb_budget_equals_plan",
    ):
        assert checks[name].evaluate([(0.0,)])[0] is True
        assert checks[name].evaluate([(4.2,)])[0] is False
    assert checks["competitor_rows_equal_silver"].evaluate([(0,)])[0] is True
    assert checks["competitor_rows_equal_silver"].evaluate([(3,)])[0] is False


def test_promo_roi_and_elasticity_measures_exist_in_the_extended_views(project_dir):
    views = metric_views(project_dir)
    promo = measure_names(views["merchandising_promo_metrics"])
    assert {"promo_inc_margin", "promo_cost", "promo_roi", "promo_roi_before_funding"} <= promo
    price = measure_names(views["merchandising_price_metrics"])
    assert {"price_elasticity", "markdown_sell_through", "markdown_margin_pct"} <= price


def test_new_pages_read_declared_datasets_and_come_before_about(project_dir):
    board = dashboard(project_dir)
    names = [p["name"] for p in board["pages"]]
    assert names[-2:] == ["about", "filters"]
    for page in ("assortment", "price_competition", "promo_roi", "vendors", "otb"):
        assert page in names and names.index(page) < names.index("about")
    datasets = {d["name"] for d in board["datasets"]}
    for page in board["pages"]:
        for item in page["layout"]:
            for query in item["widget"].get("queries", []):
                assert query["query"]["datasetName"] in datasets
