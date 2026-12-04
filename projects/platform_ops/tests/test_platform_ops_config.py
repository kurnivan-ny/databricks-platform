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


def test_bundle_has_no_job_so_run_is_skipped():
    text = "\n".join(p.read_text(encoding="utf-8") for p in (PROJECT / "resources").glob("*.yml"))
    assert "jobs:" not in text
    assert "nothing to run" in (REPO / "scripts" / "bundle.sh").read_text(encoding="utf-8")


# ------------------------------------------------------------------ dashboard


def test_datasets_read_only_ops_tables_by_bare_name(dashboard):
    for dataset in dashboard["datasets"]:
        sql = "".join(dataset["queryLines"])
        assert "__CATALOG__" not in sql and not re.search(r"\b(dev|prod)\.ops\.", sql)
        tables = set(re.findall(r"\b(?:FROM|JOIN)\s+([a-z_]+)\b", sql))
        ctes = set(re.findall(r"\b([a-z_]+) AS \(", sql))
        assert tables - ctes <= OPS_TABLES, dataset["name"]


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
        ("about", "PAGE_TYPE_CANVAS"),
        ("filters", "PAGE_TYPE_GLOBAL_FILTERS"),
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


def test_filters_cover_every_dataset_that_has_the_field(dashboard):
    datasets = {d["name"]: "".join(d["queryLines"]) for d in dashboard["datasets"]}
    expected = {"run_date": "Day", "project": "Project", "source_table": "Source table"}
    seen = {}
    for _, item in widgets(dashboard, "PAGE_TYPE_GLOBAL_FILTERS"):
        for field in item["widget"]["spec"]["encodings"]["fields"]:
            seen.setdefault(field["fieldName"], set()).add(field["queryName"].rsplit("_", 1)[0])
    assert set(seen) == set(expected)
    day = next(i["widget"] for _, i in widgets(dashboard) if i["widget"]["name"] == "filter_day")
    assert day["spec"]["selection"]["defaultSelection"]["range"]["min"]["value"] == "now-13d/d"
    for field in expected:
        bound = {
            q["query"]["datasetName"]
            for _, i in widgets(dashboard, "PAGE_TYPE_GLOBAL_FILTERS")
            for q in i["widget"]["queries"]
            if q["query"]["fields"][0]["name"] == field
        }
        assert bound, field
        for name in bound:
            assert re.search(rf"\b{field}\b", datasets[name])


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
    assert marked == {"failures", "schema_changes", "daily_volume"}
    assert not [name for name, sql in datasets.items() if "NOT EXISTS" in sql]
