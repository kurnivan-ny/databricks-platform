"""Static checks of the platform_ops bundle and its two dashboards (no workspace needed)."""

import json
import re
from pathlib import Path

import pytest
import yaml
from platform_common.ops_log import TABLE_DDL

PROJECT = Path(__file__).resolve().parents[1]
REPO = PROJECT.parents[1]
OPS_TABLES = set(TABLE_DDL)


@pytest.fixture(scope="module")
def bundle():
    return yaml.safe_load((PROJECT / "databricks.yml").read_text(encoding="utf-8"))


def load_dashboard(name):
    path = PROJECT / "dashboards" / f"{name}.lvdash.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def dashboard():
    """Platform Ops: overview, ingestion, jobs and runs, data quality."""
    return load_dashboard("platform_ops")


@pytest.fixture(scope="module")
def usage_dashboard():
    """Platform Usage & Governance: usage and cost, access."""
    return load_dashboard("platform_usage")


@pytest.fixture(scope="module", params=["platform_ops", "platform_usage"])
def both(request):
    """(file name, dashboard) for each of the two admin dashboards."""
    return request.param, load_dashboard(request.param)


def widgets(dashboard, page_type=None):
    for page in dashboard["pages"]:
        if page_type and page.get("pageType") != page_type:
            continue
        for item in page["layout"]:
            yield page, item


# ------------------------------------------------------------------ bundle


def test_targets_and_naming_follow_the_platform_rules(bundle):
    assert bundle["targets"]["dev"]["variables"]["catalog"] == "dev"
    assert bundle["targets"]["prod"]["variables"]["catalog"] == "prod"
    assert bundle["targets"]["prod"]["mode"] == "production"
    assert bundle["variables"]["name_prefix"]["default"] == ""
    assert "name_prefix" not in bundle["targets"]["prod"].get("variables", {})
    assert bundle["targets"]["dev"]["variables"]["name_prefix"] == "[dev] "
    for target in ("dev", "prod"):
        assert bundle["targets"][target]["presets"]["tags"]["environment"] == target
    resource = (PROJECT / "resources" / "dashboard.yml").read_text(encoding="utf-8")
    assert '"${var.name_prefix}Platform Ops"' in resource
    assert "dataset_schema: ${var.ops_schema}" in resource


def test_bundle_has_no_daily_job_so_ci_run_is_skipped():
    """CI runs <project>_daily; platform_ops only has the weekly retention job."""
    text = "\n".join(p.read_text(encoding="utf-8") for p in (PROJECT / "resources").glob("*.yml"))
    assert "platform_ops_daily:" not in text
    assert "    platform_ops_retention:" in text
    assert "nothing to run" in (REPO / "scripts" / "bundle.sh").read_text(encoding="utf-8")


def test_alerts_query_this_catalog_and_are_paused_in_dev(bundle):
    alerts = yaml.safe_load((PROJECT / "resources" / "alerts.yml").read_text(encoding="utf-8"))
    alerts = alerts["resources"]["alerts"]
    assert set(alerts) == {"tables_need_attention", "data_quality_failing", "unusual_volume"}
    for name, alert in alerts.items():
        assert "${var.catalog}.${var.ops_schema}." in alert["query_text"], name
        assert alert["schedule"]["pause_status"] == "${var.alert_pause_status}"
        source = alert["evaluation"]["source"]["name"]
        assert re.search(rf"\bAS {source}\b", alert["query_text"]), name
        subscriber = alert["evaluation"]["notification"]["subscriptions"][0]
        assert subscriber == {"user_email": "${workspace.current_user.userName}"}
    assert bundle["targets"]["dev"]["variables"]["alert_pause_status"] == "PAUSED"
    assert bundle["variables"]["alert_pause_status"]["default"] == "UNPAUSED"


def test_retention_rules_are_valid_and_cover_only_history_tables():
    from platform_common.retention import load_rules

    rules = {r.table: r for r in load_rules(PROJECT / "src" / "retention.yml")}
    assert set(rules) <= OPS_TABLES
    assert rules["dq_failures"].days == 30
    assert not {"ingestion_watermarks", "ingestion_sources"} & set(rules)


# ------------------------------------------------------------------ dashboard


# Besides the ops tables (bare names, schema from the bundle), the Access & usage page reads
# the ABAC access table of the same catalog and system tables (audit, query history and, for
# Usage & cost, billing, job and warehouse names).
OTHER_SOURCES = {
    "information_schema.tables",
    "governance.user_access",
    "system.access.audit",
    "system.query.history",
    "system.billing.usage",
    "system.billing.list_prices",
    "system.lakeflow.jobs",
    "system.lakeflow.job_run_timeline",
    "system.lakeflow.job_task_run_timeline",
    "system.compute.warehouses",
    "system.information_schema.tables",
    "system.access.table_lineage",
    "system.access.column_lineage",
    "system.storage.predictive_optimization_operations_history",
}


def test_datasets_read_only_ops_governance_and_system_tables(both):
    for dataset in both[1]["datasets"]:
        sql = "".join(dataset["queryLines"])
        assert "__CATALOG__" not in sql and not re.search(r"\b(dev|prod)\.", sql)
        tables = set(re.findall(r"\b(?:FROM|JOIN)\s+([a-z_][a-z_.]*)\b", sql))
        ctes = set(re.findall(r"\b([a-z_]+) AS \(", sql))
        assert tables - ctes <= OPS_TABLES | OTHER_SOURCES, dataset["name"]


def test_every_widget_query_uses_a_known_dataset_and_field(both):
    dashboard = both[1]
    datasets = {d["name"]: "".join(d["queryLines"]) for d in dashboard["datasets"]}
    for _, item in widgets(dashboard):
        for query in item["widget"].get("queries", []):
            spec = query["query"]
            assert spec["datasetName"] in datasets
            for field in spec.get("fields", []):  # parameter-bound filter queries have none
                for column in re.findall(r"`(\w+)`", field["expression"]):
                    assert re.search(rf"\b{column}\b", datasets[spec["datasetName"]]), column


def test_pages_match_the_sales_design(both):
    name, dashboard = both
    sales = json.loads(
        (REPO / "projects/sales/dashboards/sales_overview.lvdash.json").read_text(encoding="utf-8")
    )
    assert dashboard["uiSettings"] == sales["uiSettings"]
    pages = [(p["name"], p["pageType"]) for p in dashboard["pages"]]
    expected = {
        "platform_ops": ["overview", "ingestion", "jobs", "quality", "about"],
        "platform_usage": [
            "usage_cost",
            "access",
            "sql_perf",
            "lineage",
            "storage",
            "audit",
            "about",
        ],
    }[name]
    assert pages == [(page, "PAGE_TYPE_CANVAS") for page in expected]
    for page in dashboard["pages"]:
        if page["pageType"] != "PAGE_TYPE_CANVAS":
            continue
        top = {
            i["widget"]["name"]: i["position"] for i in page["layout"] if i["position"]["y"] == 0
        }
        assert any(n.endswith("_header") for n in top), page["name"]
        assert any(n.endswith("_freshness") for n in top), page["name"]


def test_pages_use_12_column_grid_without_overlaps(both):
    for page in both[1]["pages"]:
        cells = set()
        for item in page["layout"]:
            pos = item["position"]
            assert pos["x"] + pos["width"] <= 12, item["widget"]["name"]
            for x in range(pos["x"], pos["x"] + pos["width"]):
                for y in range(pos["y"], pos["y"] + pos["height"]):
                    assert (x, y) not in cells, (
                        f"{page['name']}: overlap at {item['widget']['name']}"
                    )
                    cells.add((x, y))


def test_about_page_names_owner_and_repo(both):
    dashboard = both[1]
    about = next(p for p in dashboard["pages"] if p["name"] == "about")
    text = "".join(
        "".join(i["widget"]["multilineTextboxSpec"]["lines"])
        for i in about["layout"]
        if "multilineTextboxSpec" in i["widget"]
    )
    assert "kurnivan-ny" in text
    assert "github.com/kurnivan-ny/databricks-platform" in text


FILTER_VALUE_DATASETS = {
    "cost_filter_values",
    "ov_filter_values",
    "jobs_filter_values",
    "perf_filter_values",
    "lin_filter_values",
    "sto_filter_values",
    "sto_days",
    "aud_filter_values",
}
LONG_RANGE_PAGES = {"usage_cost", "lineage", "storage"}  # default day filter: 30 days


def test_filters_are_per_page_and_bound_to_that_pages_datasets(both):
    dashboard = both[1]
    """Page-level filters (no global filter page): each filter only touches its own page."""
    datasets = {d["name"]: "".join(d["queryLines"]) for d in dashboard["datasets"]}
    expected = {
        "overview": {"environment"},
        "jobs": {"run_date", "environment", "project", "job"},
        "ingestion": {"run_date", "project", "source_table"},
        "quality": {"run_date", "project", "layer", "dimension"},
        "access": {"view_date", "dashboard"},
        "usage_cost": {"usage_date", "environment", "product"},
        "sql_perf": {"query_date", "source", "warehouse", "user_email"},
        "lineage": {"event_date", "project", "reader"},
        "storage": {"op_date", "catalog_name", "table_type"},
        "audit": {"event_date", "user_email", "service"},
        "about": set(),
    }
    assert not [p for p in dashboard["pages"] if p["name"] not in expected]
    for page in dashboard["pages"]:
        items = [i["widget"] for i in page["layout"]]
        filters = [w for w in items if w.get("spec", {}).get("widgetType", "").startswith("filter")]
        used = {
            q["query"]["datasetName"]
            for w in items
            if w not in filters
            for q in w.get("queries", [])
        }
        fields = set()
        for widget in filters:
            for query in widget["queries"]:
                spec = query["query"]
                dataset = spec["datasetName"]
                if "parameters" in spec:  # bound by dataset parameter (Usage & cost)
                    keyword = spec["parameters"][0]["keyword"]
                    declared = {
                        p["keyword"]
                        for d in dashboard["datasets"]
                        if d["name"] == dataset
                        for p in d.get("parameters", [])
                    }
                    assert keyword in declared, (page["name"], dataset)
                    assert dataset in used, (page["name"], widget["name"])
                    continue
                field = spec["fields"][0]["name"]
                fields.add(field)
                # the option list of a parameter-bound filter comes from a values dataset
                assert dataset in used | FILTER_VALUE_DATASETS, (page["name"], widget["name"])
                assert re.search(rf"\b{field}\b", datasets[dataset])
        assert fields == expected[page["name"]], page["name"]
        days = [w for w in filters if w["spec"]["widgetType"] == "filter-date-range-picker"]
        default = "now-29d/d" if page["name"] in LONG_RANGE_PAGES else "now-13d/d"
        for day in days:
            assert day["spec"]["selection"]["defaultSelection"]["range"]["min"]["value"] == default


def test_status_columns_are_coloured(dashboard):
    table = next(
        i["widget"] for _, i in widgets(dashboard) if i["widget"]["name"] == "table_status"
    )
    styled = {
        c["fieldName"]: c["style"]["rules"]
        for c in table["spec"]["encodings"]["columns"]
        if "style" in c
    }
    assert set(styled) == {"status", "freshness"}
    colours = {
        r["condition"]["operand"]["value"]: r["foregroundColor"] for r in styled["freshness"]
    }
    assert colours == {"Fresh": "#00A972", "Stale": "#F2A600", "Failed": "#E5484D"}


def test_only_naturally_empty_datasets_may_be_empty_and_none_fake_rows(both):
    name, dashboard = both
    """No placeholder rows (they would show NULLs and pollute the filters); datasets that
    are normally empty are marked so verify_dashboards accepts zero rows."""
    from verify_dashboards import MAY_BE_EMPTY

    datasets = {d["name"]: "".join(d["queryLines"]) for d in dashboard["datasets"]}
    marked = {name for name, sql in datasets.items() if MAY_BE_EMPTY in sql}
    assert (
        marked
        == {
            "platform_ops": {
                "failures",
                "schema_changes",
                "daily_volume",
                "volume_check",
                "dq_samples",
                "dq_failing_rules",
                "dq_rule_history",
                "dq_errors",
                "ov_attention",
                "jobs_failed",
            },
            "platform_usage": {
                "access_list",
                "access_changes",
                "usage_daily",
                "usage_by_user",
                "perf_errors",
                "lin_downstream",
                "lin_cross",
                "lin_columns",
                "lin_unused",
                "sto_stale",
                "sto_po_daily",
                "sto_po_tables",
                "aud_perm",
                "aud_denied_daily",
                "aud_denied",
                "aud_tokens_daily",
                "aud_tokens_user",
                "aud_logins_daily",
                "aud_logins_user",
                "aud_secrets",
                "aud_admin",
            },
        }[name]
    )
    assert not [name for name, sql in datasets.items() if "NOT EXISTS" in sql]


def test_quality_page_colours_rule_status(dashboard):
    table = next(
        i["widget"] for _, i in widgets(dashboard) if i["widget"]["name"] == "table_dq_latest"
    )
    status = next(c for c in table["spec"]["encodings"]["columns"] if c["fieldName"] == "status")
    colours = {
        r["condition"]["operand"]["value"]: r["foregroundColor"] for r in status["style"]["rules"]
    }
    assert colours == {"PASS": "#00A972", "WARN": "#F2A600", "FAIL": "#E5484D", "ERROR": "#E5484D"}


def test_dimension_scorecard_lists_every_dq_dimension(dashboard):
    from platform_common.dq import DIMENSIONS

    sql = next(
        "".join(d["queryLines"]) for d in dashboard["datasets"] if d["name"] == "dq_dimensions"
    )
    listed = re.findall(r"\(\d, '(\w+)', '([^']+)'\)", sql)
    assert [(d.lower(), meaning) for d, meaning in listed] == list(DIMENSIONS.items())
    latest = next(
        i["widget"] for _, i in widgets(dashboard) if i["widget"]["name"] == "table_dq_latest"
    )
    assert "dimension" in [c["fieldName"] for c in latest["spec"]["encodings"]["columns"]]


# ------------------------------------------------------------------ Usage & cost page

COST_DATASETS = {
    "cost_usage",
    "cost_kpis",
    "cost_monthly",
    "cost_jobs",
    "cost_warehouse",
    "cost_filter_values",
    "cost_freshness",
}


def test_cost_datasets_price_with_list_prices_and_avoid_the_cost_table(usage_dashboard):
    dashboard = usage_dashboard
    datasets = {d["name"]: d for d in dashboard["datasets"] if d["name"] in COST_DATASETS}
    assert set(datasets) == COST_DATASETS
    for name, dataset in datasets.items():
        sql = "".join(dataset["queryLines"])
        assert "system.billing.cost" not in sql, name
        # every :keyword in the SQL is a declared parameter and the other way round
        used = set(re.findall(r"(?<![\w:]):([a-z_]+)", sql))
        declared = {p["keyword"] for p in dataset.get("parameters", [])}
        assert used == declared, name
    priced = [
        "".join(d["queryLines"])
        for n, d in datasets.items()
        if n not in ("cost_filter_values", "cost_freshness")
    ]
    for sql in priced:
        assert "system.billing.list_prices" in sql
        assert "price_end_time IS NULL OR u.usage_start_time < p.price_end_time" in sql
        assert "COALESCE(CAST(p.pricing.default AS DOUBLE), 0.0)" in sql  # unpriced = free


def test_cost_page_has_filters_kpis_charts_and_detail_table(usage_dashboard):
    dashboard = usage_dashboard
    page = next(p for p in dashboard["pages"] if p["name"] == "usage_cost")
    names = {i["widget"]["name"] for i in page["layout"]}
    assert {
        "cost_header",
        "cost_freshness",
        "cost_filter_day",
        "cost_filter_environment",
        "cost_filter_product",
        "kpi_cost_mtd",
        "kpi_cost_range",
        "kpi_dbu_range",
        "kpi_cost_per_day",
        "kpi_projected_month",
        "kpi_tagged_share",
        "chart_cost_daily",
        "chart_cost_project",
        "chart_cost_month",
        "chart_top_jobs",
        "chart_cost_warehouse",
        "table_cost_detail",
    } <= names
    kpis = [i for i in page["layout"] if i["widget"]["name"].startswith("kpi_")]
    assert len(kpis) == 6
    by_name = {i["widget"]["name"]: i["widget"] for i in page["layout"]}
    # largest project first, dev / prod / shared colours
    project = by_name["chart_cost_project"]["spec"]["encodings"]
    assert project["y"]["scale"]["sort"]["by"] == "x-reversed"
    assert {m["value"] for m in project["color"]["scale"]["mappings"]} == {"dev", "prod", "shared"}
    columns = [c["fieldName"] for c in by_name["table_cost_detail"]["spec"]["encodings"]["columns"]]
    assert columns == [
        "usage_date",
        "product",
        "sku_name",
        "project",
        "environment",
        "quantity",
        "usage_unit",
        "unit_price_label",
        "cost_usd",
    ]
    detail_sql = "".join(
        d["queryLines"][-1] for d in dashboard["datasets"] if d["name"] == "cost_usage"
    )
    assert "ORDER BY usage_date DESC, cost_usd DESC" in detail_sql
    # money is shown as USD, and every chart says it is a list-price equivalent
    for name, widget in by_name.items():
        spec = widget.get("spec", {})
        frame = spec.get("frame", {})
        if name.startswith("chart_") or name in ("kpi_cost_mtd", "kpi_cost_range"):
            assert (
                "List-price equivalent in USD; Free Edition is not billed" in frame["description"]
            )
    assert by_name["kpi_cost_mtd"]["spec"]["encodings"]["value"]["format"]["currencyCode"] == "USD"
    assert "shared" in "".join(by_name["cost_header"]["multilineTextboxSpec"]["lines"])


def test_about_page_explains_usage_and_cost(usage_dashboard):
    dashboard = usage_dashboard
    about = next(p for p in dashboard["pages"] if p["name"] == "about")
    section = next(i for i in about["layout"] if i["widget"]["name"] == "about_usage_cost")
    text = "".join(section["widget"]["multilineTextboxSpec"]["lines"])
    for phrase in ("system.billing.list_prices", "Shared", "daily compute quota", "pace DEV runs"):
        assert phrase in text


# ------------------------------------------------------------------ Overview and Jobs & runs

OVERVIEW_DATASETS = {"ov_kpis", "ov_attention", "ov_latest_jobs", "ov_filter_values"}
JOBS_DATASETS = {
    "jobs_runs",
    "jobs_duration",
    "jobs_failed",
    "jobs_tasks",
    "jobs_reliability",
    "jobs_filter_values",
    "jobs_freshness",
}


def page_of(dashboard, name):
    return next(p for p in dashboard["pages"] if p["name"] == name)


def sql_of(dashboard, name):
    return next("".join(d["queryLines"]) for d in dashboard["datasets"] if d["name"] == name)


def test_new_datasets_declare_exactly_the_parameters_they_use(dashboard):
    for name in OVERVIEW_DATASETS | JOBS_DATASETS:
        dataset = next(d for d in dashboard["datasets"] if d["name"] == name)
        used = set(re.findall(r"(?<![\w:]):([a-z_]+)", "".join(dataset["queryLines"])))
        declared = {p["keyword"] for p in dataset.get("parameters", [])}
        assert used == declared, name


def test_job_datasets_merge_hourly_timeline_rows_and_skip_deleted_jobs(dashboard):
    for name in ("jobs_runs", "ov_kpis", "ov_latest_jobs", "jobs_reliability"):
        sql = sql_of(dashboard, name)
        assert "GROUP BY job_id, run_id" in sql, name  # one row per run, not per hour
        assert "run_type = 'JOB_RUN'" in sql, name
        assert (
            "QUALIFY ROW_NUMBER() OVER (PARTITION BY job_id ORDER BY change_time DESC) = 1" in sql
        )
        assert "delete_time IS NULL" in sql, name


def test_overview_page_has_cards_attention_and_latest_run_tables(dashboard):
    page = page_of(dashboard, "overview")
    by_name = {i["widget"]["name"]: i["widget"] for i in page["layout"]}
    assert {
        "overview_header",
        "overview_freshness",
        "ov_filter_env",
        "ov_headline",
        "ov_kpi_runs_ok",
        "ov_kpi_runs_failed",
        "ov_kpi_runs_running",
        "ov_kpi_stale",
        "ov_kpi_dq",
        "ov_kpi_loads",
        "ov_kpi_cost",
        "ov_guide",
        "ov_table_attention",
        "ov_table_jobs",
    } <= set(by_name)
    # environment filter defaults to prod
    selection = by_name["ov_filter_env"]["spec"]["selection"]["defaultSelection"]["values"]
    assert selection["values"] == [{"value": "prod"}]
    assert by_name["ov_kpi_cost"]["spec"]["encodings"]["value"]["format"]["currencyCode"] == "USD"
    assert "List-price equivalent in USD" in by_name["ov_kpi_cost"]["spec"]["frame"]["description"]
    guide = "".join(by_name["ov_guide"]["multilineTextboxSpec"]["lines"])
    for phrase in ("Ingestion", "Jobs & runs", "Data quality", "Platform Usage & Governance"):
        assert phrase in guide
    # the same issue list feeds the headline count and the table
    kpis, attention = sql_of(dashboard, "ov_kpis"), sql_of(dashboard, "ov_attention")
    cte = kpis[kpis.index("failed_tasks AS (") : kpis.index("counts AS (")].rstrip().rstrip(",")
    assert cte in attention
    for issue in ("Job failed", "Load failed", "DQ rule failing", "Table stale"):
        assert f"'{issue}'" in attention
    assert "> 26" in attention  # the 26 h freshness rule of the Ingestion page
    # cost uses the same price join as the usage dashboard
    assert "price_end_time IS NULL OR u.usage_start_time < p.price_end_time" in kpis
    assert "COALESCE(CAST(p.pricing.default AS DOUBLE), 0.0)" in kpis


def test_overview_latest_run_table_colours_results_and_timing(dashboard):
    page = page_of(dashboard, "overview")
    table = next(i["widget"] for i in page["layout"] if i["widget"]["name"] == "ov_table_jobs")
    styled = {
        c["fieldName"]: {
            r["condition"]["operand"]["value"]: r["foregroundColor"] for r in c["style"]["rules"]
        }
        for c in table["spec"]["encodings"]["columns"]
        if "style" in c
    }
    assert styled["result"]["Failed"] == "#E5484D"
    assert styled["result"]["Running"] == "#F2A600"
    assert styled["result"]["Succeeded"] == "#00A972"
    assert styled["timing"] == {"On time": "#00A972", "Late": "#F2A600"}


def test_jobs_page_has_filters_kpis_charts_and_tables(dashboard):
    page = page_of(dashboard, "jobs")
    by_name = {i["widget"]["name"]: i["widget"] for i in page["layout"]}
    assert {
        "jobs_header",
        "jobs_freshness",
        "jobs_filter_day",
        "jobs_filter_env",
        "jobs_filter_project",
        "jobs_filter_job",
        "jobs_chart_runs_result",
        "jobs_chart_runs_env",
        "jobs_chart_duration",
        "jobs_chart_failure_rate",
        "jobs_table_reliability",
        "jobs_table_failed",
        "jobs_table_tasks",
    } <= set(by_name)
    assert len([n for n in by_name if n.startswith("jobs_kpi_")]) == 6
    # failure rate: largest (worst) first
    rate = by_name["jobs_chart_failure_rate"]["spec"]["encodings"]
    assert rate["y"]["scale"]["sort"]["by"] == "x-reversed"
    # widgets that ignore the day filter say so
    description = by_name["jobs_table_reliability"]["spec"]["frame"]["description"]
    assert "all history" in description and "follow the day filter" in description
    # slowest tasks come from the task timeline
    assert "system.lakeflow.job_task_run_timeline" in sql_of(dashboard, "jobs_tasks")
    columns = [
        c["fieldName"] for c in by_name["jobs_table_reliability"]["spec"]["encodings"]["columns"]
    ]
    for column in ("runs", "success_label", "avg_label", "median_label", "p95_label", "max_label"):
        assert column in columns
    assert {"last_success", "fails_in_row"} <= set(columns)


def test_about_page_explains_overview_and_jobs(dashboard):
    about = page_of(dashboard, "about")
    sections = {i["widget"]["name"]: i["widget"] for i in about["layout"]}
    overview = "".join(sections["about_overview"]["multilineTextboxSpec"]["lines"])
    jobs = "".join(sections["about_jobs"]["multilineTextboxSpec"]["lines"])
    for phrase in ("system.lakeflow.job_run_timeline", "Late", "Needs attention", "26 h"):
        assert phrase in overview
    for phrase in ("hourly", "Success rate", "Fails in a row", "Duration"):
        assert phrase in jobs


# ------------------------------------------------------------------ two admin dashboards


def test_the_split_leaves_no_moved_content_in_platform_ops(dashboard, usage_dashboard):
    ops_datasets = {d["name"] for d in dashboard["datasets"]}
    usage_datasets = {d["name"] for d in usage_dashboard["datasets"]}
    moved = COST_DATASETS | {
        "access_list",
        "access_kpis",
        "access_changes",
        "usage_daily",
        "usage_by_user",
        "usage_kpis",
    }
    assert not moved & ops_datasets
    assert moved <= usage_datasets
    ops_text = json.dumps(dashboard)
    assert "system.access.audit" not in ops_text
    # the only billing read in Platform Ops is the cost card of the Overview
    billing = {
        d["name"] for d in dashboard["datasets"] if "system.billing" in "".join(d["queryLines"])
    }
    assert billing == {"ov_kpis"}
    assert "about_usage_cost" not in ops_text
    ops_about = next(p for p in dashboard["pages"] if p["name"] == "about")
    assert "about_usage_cost" not in {i["widget"]["name"] for i in ops_about["layout"]}


def test_both_dashboards_are_deployed_by_the_bundle_with_the_same_settings():
    resource = yaml.safe_load((PROJECT / "resources" / "dashboard.yml").read_text(encoding="utf-8"))
    dashboards = resource["resources"]["dashboards"]
    assert set(dashboards) == {"platform_ops", "platform_usage"}
    names = {k: v["display_name"] for k, v in dashboards.items()}
    assert names == {
        "platform_ops": "${var.name_prefix}Platform Ops",
        "platform_usage": "${var.name_prefix}Platform Usage & Governance",
    }
    for key, dash in dashboards.items():
        assert dash["file_path"] == f"../.build/dashboards/{key}.lvdash.json"
        assert (PROJECT / "dashboards" / f"{key}.lvdash.json").exists()
        assert dash["warehouse_id"] == "${var.warehouse_id}"
        assert dash["dataset_catalog"] == "${var.catalog}"
        assert dash["dataset_schema"] == "${var.ops_schema}"
        assert dash["embed_credentials"] is False
        assert "permissions" not in dash  # admins only: the bundle-level permissions apply


# ------------------------------------------------------------------ retired sources

CURRENT_STATE_DATASETS = {
    "freshness",
    "latest_status",
    "ops_status",
    "dq_dimensions",
    "table_health",
    "volume_check",
    "ov_kpis",
    "ov_attention",
}
HISTORY_DATASETS = {"runs", "daily_volume", "failures", "schema_changes", "watermark_progress"}
RETIRED_RULE = "replace(target_table, '`', '')"


def test_current_state_datasets_only_count_sources_whose_table_exists(dashboard):
    """Retired sources (dropped bronze table) leave current status; history keeps them."""
    for name in CURRENT_STATE_DATASETS:
        sql = sql_of(dashboard, name)
        assert "current_targets AS (" in sql, name
        assert "information_schema.tables" in sql, name
        assert RETIRED_RULE in sql, name
        assert sql.count("ingestion_runs") == 1, name  # only inside the current_runs CTE
    for name in HISTORY_DATASETS:
        sql = sql_of(dashboard, name)
        assert "current_targets" not in sql, name
        assert "ingestion_runs" in sql, name


def test_current_targets_cte_is_identical_everywhere(dashboard):
    blocks = set()
    for name in CURRENT_STATE_DATASETS:
        sql = sql_of(dashboard, name)
        start = sql.index("current_targets AS (")
        end = sql.index("\n)", sql.index("current_runs AS ("))
        blocks.add(sql[start:end])
    assert len(blocks) == 1


def test_ingestion_alerts_only_count_sources_whose_table_exists():
    alerts = yaml.safe_load((PROJECT / "resources" / "alerts.yml").read_text(encoding="utf-8"))
    alerts = alerts["resources"]["alerts"]
    for name in ("tables_need_attention", "unusual_volume"):
        sql = alerts[name]["query_text"]
        assert "current_targets AS (" in sql, name
        assert "${var.catalog}.information_schema.tables" in sql, name
        assert RETIRED_RULE in sql, name
    assert "current_targets" not in alerts["data_quality_failing"]["query_text"]


def test_volume_alert_checks_missing_rows_only_on_tables_that_load_daily():
    """Small tables such as store feedback have days without rows."""
    alerts = yaml.safe_load((PROJECT / "resources" / "alerts.yml").read_text(encoding="utf-8"))
    sql = alerts["resources"]["alerts"]["unusual_volume"]["query_text"]
    assert "HAVING COUNT(DISTINCT CAST(started_at AS DATE)) >= 5" in sql
    assert "r.rows_26h = 0 AND b.avg_prior >= 10 AND d.source_table IS NOT NULL" in sql
