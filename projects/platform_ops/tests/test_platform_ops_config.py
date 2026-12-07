"""Static checks of the platform_ops bundle and its dashboard (no workspace needed)."""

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


@pytest.fixture(scope="module")
def dashboard():
    path = PROJECT / "dashboards" / "platform_ops.lvdash.json"
    return json.loads(path.read_text(encoding="utf-8"))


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
# the ABAC access table of the same catalog and two system tables.
OTHER_SOURCES = {"governance.user_access", "system.access.audit", "system.query.history"}


def test_datasets_read_only_ops_governance_and_system_tables(dashboard):
    for dataset in dashboard["datasets"]:
        sql = "".join(dataset["queryLines"])
        assert "__CATALOG__" not in sql and not re.search(r"\b(dev|prod)\.", sql)
        tables = set(re.findall(r"\b(?:FROM|JOIN)\s+([a-z_][a-z_.]*)\b", sql))
        ctes = set(re.findall(r"\b([a-z_]+) AS \(", sql))
        assert tables - ctes <= OPS_TABLES | OTHER_SOURCES, dataset["name"]


def test_every_widget_query_uses_a_known_dataset_and_field(dashboard):
    datasets = {d["name"]: "".join(d["queryLines"]) for d in dashboard["datasets"]}
    for _, item in widgets(dashboard):
        for query in item["widget"].get("queries", []):
            spec = query["query"]
            assert spec["datasetName"] in datasets
            for field in spec["fields"]:
                for column in re.findall(r"`(\w+)`", field["expression"]):
                    assert re.search(rf"\b{column}\b", datasets[spec["datasetName"]]), column


def test_pages_match_the_sales_design(dashboard):
    sales = json.loads(
        (REPO / "projects/sales/dashboards/sales_overview.lvdash.json").read_text(encoding="utf-8")
    )
    assert dashboard["uiSettings"] == sales["uiSettings"]
    pages = [(p["name"], p["pageType"]) for p in dashboard["pages"]]
    assert pages == [
        ("ingestion", "PAGE_TYPE_CANVAS"),
        ("quality", "PAGE_TYPE_CANVAS"),
        ("access", "PAGE_TYPE_CANVAS"),
        ("about", "PAGE_TYPE_CANVAS"),
    ]
    for page in dashboard["pages"]:
        if page["pageType"] != "PAGE_TYPE_CANVAS":
            continue
        top = {
            i["widget"]["name"]: i["position"] for i in page["layout"] if i["position"]["y"] == 0
        }
        assert any(n.endswith("_header") for n in top), page["name"]
        assert any(n.endswith("_freshness") for n in top), page["name"]


def test_pages_use_12_column_grid_without_overlaps(dashboard):
    for page in dashboard["pages"]:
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


def test_about_page_names_owner_and_repo(dashboard):
    about = next(p for p in dashboard["pages"] if p["name"] == "about")
    text = "".join(
        "".join(i["widget"]["multilineTextboxSpec"]["lines"])
        for i in about["layout"]
        if "multilineTextboxSpec" in i["widget"]
    )
    assert "kurnivan-ny" in text
    assert "github.com/kurnivan-ny/databricks-platform" in text


def test_filters_are_per_page_and_bound_to_that_pages_datasets(dashboard):
    """Page-level filters (no global filter page): each filter only touches its own page."""
    datasets = {d["name"]: "".join(d["queryLines"]) for d in dashboard["datasets"]}
    expected = {
        "ingestion": {"run_date", "project", "source_table"},
        "quality": {"run_date", "project", "layer", "dimension"},
        "access": {"view_date", "dashboard"},
        "about": set(),
    }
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
                field = query["query"]["fields"][0]["name"]
                fields.add(field)
                assert query["query"]["datasetName"] in used, (page["name"], widget["name"])
                assert re.search(rf"\b{field}\b", datasets[query["query"]["datasetName"]])
        assert fields == expected[page["name"]], page["name"]
        days = [w for w in filters if w["spec"]["widgetType"] == "filter-date-range-picker"]
        for day in days:
            assert (
                day["spec"]["selection"]["defaultSelection"]["range"]["min"]["value"] == "now-13d/d"
            )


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


def test_only_naturally_empty_datasets_may_be_empty_and_none_fake_rows(dashboard):
    """No placeholder rows (they would show NULLs and pollute the filters); datasets that
    are normally empty are marked so verify_dashboards accepts zero rows."""
    from verify_dashboards import MAY_BE_EMPTY

    datasets = {d["name"]: "".join(d["queryLines"]) for d in dashboard["datasets"]}
    marked = {name for name, sql in datasets.items() if MAY_BE_EMPTY in sql}
    assert marked == {
        "failures",
        "schema_changes",
        "daily_volume",
        "volume_check",
        "dq_samples",
        "dq_failing_rules",
        "dq_rule_history",
        "dq_errors",
        "access_list",
        "access_changes",
        "usage_daily",
        "usage_by_user",
    }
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
