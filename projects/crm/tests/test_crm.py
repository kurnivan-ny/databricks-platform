"""CRM-specific static checks: privacy, ABAC tags, dependencies, dashboard vs metric views."""

import importlib.util
import json
import re

import yaml
from platform_common.bundle import project_jobs
from platform_common.metric_views import dimension_names, load_definitions, measure_names
from platform_common.tables import load_registry

PII_COLUMNS = ("full_name", "email", "phone", "birth_date")
VIEWS = (
    "crm_member_metrics",
    "crm_store_metrics",
    "crm_campaign_metrics",
    "crm_campaign_detail_metrics",
    "crm_service_metrics",
    "crm_nps_metrics",
    "crm_rfm_metrics",
    "crm_voucher_metrics",
)


def registry(project_dir):
    return load_registry(project_dir / "src" / "tables" / "tables.yml")


def metric_views(project_dir):
    return {
        d.name: yaml.safe_load(d.yaml_text)
        for d in load_definitions(project_dir / "src" / "metric_views")
    }


def dashboard(project_dir):
    path = project_dir / "dashboards" / "crm_overview.lvdash.json"
    return json.loads(path.read_text(encoding="utf-8"))


def entrypoint(project_dir):
    path = project_dir / "src" / "jobs" / "entrypoint.py"
    spec = importlib.util.spec_from_file_location("crm_entrypoint", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_view_has_a_star_source_in_gold(project_dir):
    views = metric_views(project_dir)
    assert set(views) == set(VIEWS)
    gold = {t.name for t in registry(project_dir).tables if t.layer == "gold"}
    for name, spec in views.items():
        table = spec["source"].rsplit(".", 1)[-1]
        assert table in gold, (name, table)
        for join in spec.get("joins", []):
            assert join["source"].endswith((".dim_store", ".dim_customer")), name
            assert "is_current" in join["on"], name


def test_personal_data_never_leaves_bronze(project_dir):
    """Names, e-mails, phones and birth dates are read by nothing but the bronze load."""
    for path in (project_dir / "src" / "tables").rglob("*.sql"):
        text = "\n".join(
            line for line in path.read_text(encoding="utf-8").splitlines() if "--" not in line
        )
        for column in PII_COLUMNS:
            assert not re.search(rf"\b{column}\b", text), (path.name, column)


def test_gold_facts_carry_region_and_tag_it(project_dir):
    gold = [t for t in registry(project_dir).tables if t.layer == "gold"]
    assert {t.name for t in gold} == {
        "dim_customer",
        "fct_crm_customer_month",
        "fct_crm_store_month",
        "fct_crm_campaign",
        "fct_crm_campaign_month",
        "fct_crm_service_month",
        "fct_crm_nps_month",
        "fct_crm_member_rfm_month",
        "fct_crm_voucher_month",
    }
    for table in gold:
        assert table.column_tags["region"] in (
            {"row_scope": "region"},
            {"row_scope": "store_region"},
        ), table.name


def test_money_like_columns_are_confidential(project_dir):
    tags = {t.name: t.column_tags for t in registry(project_dir).tables}
    for column in ("cost_allocated",):
        assert tags["fct_crm_campaign"][column] == {"sensitivity": "confidential"}
    for column in ("cost_allocated", "closed_cost", "cost_allocated_py", "closed_cost_py"):
        assert tags["fct_crm_campaign_month"][column] == {"sensitivity": "confidential"}
    for column in ("points_balance_end", "points_balance_end_py"):
        assert tags["fct_crm_customer_month"][column] == {"sensitivity": "confidential"}
    for column in ("discount_cost", "discount_cost_py"):
        assert tags["fct_crm_voucher_month"][column] == {"sensitivity": "confidential"}
    assert tags["fct_crm_member_rfm_month"]["gross_margin_12m"] == {"sensitivity": "confidential"}


def test_crm_reads_other_projects_through_gold_only(project_dir):
    for path in (project_dir / "src" / "tables").rglob("*.sql"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\$\{silver_schema\}\.(sales|core|inventory|finance)_", text), path
        for ref in re.findall(r"\$\{gold_schema\}\.(\w+)", text):
            assert ref in {
                "dim_store",
                "dim_customer",
                "fct_sales_store_day",
                "fct_sales_member_txn",
                "fct_crm_campaign",
                "fct_crm_customer_month",
            }, (path.name, ref)


def test_job_runs_after_sales_with_quality_checks(project_dir, repo_root):
    (job,) = project_jobs(project_dir).values()
    assert any(t["task_key"] == "quality_checks" for t in job["tasks"])
    sales_init = (repo_root / "projects" / "sales" / "resources" / "__init__.py").read_text(
        encoding="utf-8"
    )
    sales_cron = re.search(r'cron="([^"]+)"', sales_init).group(1).split()
    crm_cron = job["schedule"]["quartz_cron_expression"].split()
    # quartz: seconds minutes hours ...
    assert (int(crm_cron[2]), int(crm_cron[1])) > (int(sales_cron[2]), int(sales_cron[1]))


def test_quality_checks_are_unique_and_target_the_facts(project_dir):
    checks = entrypoint(project_dir).build_checks("dev", "silver", "gold")
    names = [c.name for c in checks]
    assert len(set(names)) == len(names)
    sql = " ".join(c.sql for c in checks)
    for table in ("fct_crm_customer_month", "fct_crm_store_month", "fct_crm_service_month"):
        assert f"`dev`.`gold`.`{table}`" in sql
    assert "`dev`.`silver`.`crm_loyalty_ledger`" in sql
    assert "`dev`.`gold`.`fct_sales_member_txn`" in sql
    assert {"points_balance_equals_ledger", "member_sales_equal_sales_fact"} <= set(names)


def test_dashboard_fields_exist_in_the_metric_views(project_dir):
    views = metric_views(project_dir)
    board = dashboard(project_dir)
    assets = {
        d["name"]: d["asset_name"].rsplit(".", 1)[-1]
        for d in board["datasets"]
        if "asset_name" in d
    }
    assert set(assets.values()) == {
        "crm_member_metrics",
        "crm_store_metrics",
        "crm_campaign_metrics",
        "crm_service_metrics",
        "crm_nps_metrics",
        "crm_rfm_metrics",
        "crm_voucher_metrics",
    }
    for page in board["pages"]:
        for item in page["layout"]:
            for query in item["widget"].get("queries", []):
                view = assets.get(query["query"]["datasetName"])
                if view is None:
                    continue
                for field in query["query"].get("fields", []):
                    expr = field["expression"]
                    measure = re.fullmatch(r"MEASURE\(`(\w+)`\)", expr)
                    if measure:
                        assert measure.group(1) in measure_names(views[view]), (view, expr)
                    else:
                        assert expr.strip("`") in dimension_names(views[view]), (view, expr)
    # SQL datasets may only call measures that exist in the view they read
    for dataset in board["datasets"]:
        sql = "".join(dataset.get("queryLines", []))
        read = re.findall(r"FROM (crm_\w+)", sql)
        for measure in re.findall(r"MEASURE\((\w+)\)", sql):
            assert any(measure in measure_names(views[v]) for v in read), (dataset["name"], measure)


def test_design_matches_the_sales_dashboard(project_dir, repo_root):
    sales = json.loads(
        (repo_root / "projects/sales/dashboards/sales_overview.lvdash.json").read_text(
            encoding="utf-8"
        )
    )
    board = dashboard(project_dir)
    assert board["uiSettings"] == sales["uiSettings"]
    assert [p["pageType"] for p in board["pages"]][-1] == "PAGE_TYPE_GLOBAL_FILTERS"
    assert [p["displayName"] for p in board["pages"]] == [
        "Overview",
        "Members & loyalty",
        "Campaigns",
        "Customer service",
        "RFM & retention",
        "Loyalty & NPS",
        "O2O vouchers",
        "About",
        "Filters",
    ]
    for page in board["pages"][:7]:
        kpis = [i for i in page["layout"] if i["widget"]["name"].startswith("kpi_")]
        assert len(kpis) == 6, page["name"]  # a row of six cards, as on Sales
        for item in kpis:
            target = item["widget"]["spec"]["encodings"]["target"]
            assert target["displayName"] == "LY", item["widget"]["name"]
            assert item["position"]["width"] == 2 and item["position"]["height"] == 4


def test_month_filter_leaves_trends_alone(project_dir):
    widgets = {
        i["widget"]["name"]: i["widget"]
        for p in dashboard(project_dir)["pages"]
        for i in p["layout"]
    }
    bound = {q["query"]["datasetName"] for q in widgets["filter_month"]["queries"]}
    assert not {b for b in bound if b.endswith("_all_months")}


def test_new_sources_are_silver_cleaned_and_value_lists_match(project_dir):
    sources = yaml.safe_load((project_dir / "src" / "ingestion" / "sources.yml").read_text("utf-8"))
    assert "nps_responses" in {t["source"] for t in sources["tables"]}
    tables = {t.name: t for t in registry(project_dir).tables}
    assert tables["crm_nps_responses"].layer == "silver"
    dq = yaml.safe_load((project_dir / "src" / "quality" / "dq_checks.yml").read_text("utf-8"))
    bronze = {
        v.strip("'")
        for t in dq["tables"]
        if t["table"] == "crm_nps_responses" and t["layer"] == "bronze"
        for c in t["checks"]
        if c["name"] == "channel_known"
        for v in c["check"]["arguments"]["allowed"]
    }
    silver = set(
        re.findall(r"'([A-Z_]+)'", tables["crm_nps_responses"].expect_or_drop["valid_channel"])
    )
    assert bronze == silver == {"STORE", "ONLINE"}


def test_rfm_segments_and_nps_classes_follow_the_documented_rules(project_dir):
    rfm = (project_dir / "src/tables/gold/fct_crm_member_rfm_month.sql").read_text("utf-8")
    for segment in ("New", "Champions", "Loyal", "At risk", "Hibernating", "Potential"):
        assert f"'{segment}'" in rfm
    nps = (project_dir / "src/tables/gold/fct_crm_nps_month.sql").read_text("utf-8")
    assert "score >= 9" in nps and "BETWEEN 7 AND 8" in nps and "score <= 6" in nps
    views = metric_views(project_dir)
    assert "100 * (MEASURE(promoter_count) - MEASURE(detractor_count))" in "".join(
        m["expr"] for m in views["crm_nps_metrics"]["measures"] if m["name"] == "nps"
    )
    clv = {m["name"]: m["expr"] for m in views["crm_rfm_metrics"]["measures"]}
    assert "LEAST(36" in clv["expected_lifetime_months"]
    assert clv["clv"] == "MEASURE(monthly_margin_per_member) * MEASURE(expected_lifetime_months)"


def test_voucher_sources_are_silver_cleaned_and_value_lists_match(project_dir):
    sources = yaml.safe_load((project_dir / "src" / "ingestion" / "sources.yml").read_text("utf-8"))
    assert {"vouchers", "voucher_redemptions"} <= {t["source"] for t in sources["tables"]}
    tables = {t.name: t for t in registry(project_dir).tables}
    dq = yaml.safe_load((project_dir / "src" / "quality" / "dq_checks.yml").read_text("utf-8"))

    def bronze(table, check):
        return {
            v.strip("'")
            for t in dq["tables"]
            if t["table"] == table and t["layer"] == "bronze"
            for c in t["checks"]
            if c["name"] == check
            for v in c["check"]["arguments"]["allowed"]
        }

    def silver(table, rule):
        return set(re.findall(r"'([A-Z_]+)'", tables[table].expect_or_drop[rule]))

    pairs = (
        ("crm_vouchers", "issuing_channel_known", "valid_issuing_channel", {"STORE", "ONLINE"}),
        ("crm_vouchers", "voucher_type_known", "valid_voucher_type", {"FIXED", "PERCENT"}),
        (
            "crm_vouchers",
            "status_known",
            "valid_status",
            {"ACTIVE", "REDEEMED", "EXPIRED"},
        ),
        (
            "crm_voucher_redemptions",
            "redemption_channel_known",
            "valid_redemption_channel",
            {"STORE", "ONLINE"},
        ),
    )
    for table, check, rule, expected in pairs:
        assert bronze(table, check) == silver(table, rule) == expected, (table, rule)


def test_voucher_facts_follow_the_documented_definitions(project_dir):
    gold = (project_dir / "src/tables/gold/fct_crm_voucher_month.sql").read_text("utf-8")
    assert "r.redemption_channel <> v.issuing_channel" in gold  # cross-channel
    assert "DATE_SUB(v.redeemed_date, 90)" in gold  # baseline basket window
    views = metric_views(project_dir)
    exprs = {m["name"]: m["expr"] for m in views["crm_voucher_metrics"]["measures"]}
    assert exprs["redemption_rate"].startswith("MEASURE(vouchers_redeemed) / NULLIF(")
    assert "vouchers_redeemed) + MEASURE(vouchers_expired)" in exprs["settled_redemption_rate"]
    assert exprs["cross_channel_share"] == (
        "MEASURE(cross_channel_redeemed) / NULLIF(MEASURE(vouchers_redeemed), 0)"
    )


def test_empty_until_data_accrues_datasets_say_so(project_dir):
    spec = yaml.safe_load((project_dir / "dashboards" / "crm_overview.spec.yml").read_text("utf-8"))
    (card,) = [d for d in spec["datasets"] if d.get("name") == "scorecard_vouchers"]
    assert "-- verify: may be empty" in card["sql"]
