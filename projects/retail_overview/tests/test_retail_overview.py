"""Retail Overview static checks: targets seed, job, alerts, registry, metric views, dashboard."""

import importlib.util
import json
import re

import yaml
from platform_common.metric_views import dimension_names, load_definitions, measure_names
from retail_overview import checks, targets

SEED = "src/targets/kpi_targets.yml"


def _rows(project_dir):
    return targets.load_file(project_dir / SEED)


def test_seed_is_valid_and_all_placeholders(project_dir):
    rows = _rows(project_dir)
    assert targets.validate(rows) == []
    assert {r["status"] for r in rows} == {"placeholder"}, "no target is agreed yet"


def test_health_weights_add_up_to_one(project_dir):
    weights = [r["health_weight"] for r in _rows(project_dir) if r.get("health_weight")]
    assert len(weights) == 8
    assert abs(sum(weights) - 1) < 1e-9


def test_validate_rejects_bad_rows(project_dir):
    rows = _rows(project_dir)
    assert targets.validate([*rows, dict(rows[0])]), "duplicate rows"
    bad = [dict(r) for r in rows]
    bad[0]["status"] = "maybe"
    assert targets.validate(bad)


def test_period_bounds():
    start, end = targets.period_bounds("2027-03")
    assert (start.month, start.day, end.month, end.day) == (3, 1, 3, 31)
    assert targets.period_bounds("2027")[0].month == 1


def test_job_graph_and_no_schedule(project_dir):
    job = yaml.safe_load((project_dir / "resources/job.yml").read_text("utf-8"))
    body = job["resources"]["jobs"]["retail_overview_daily"]
    assert "schedule" not in body, "the orchestrator retail_daily starts this job"
    deps = {t["task_key"]: {d["task_key"] for d in t.get("depends_on", [])} for t in body["tasks"]}
    assert deps["load_targets"] == set()
    assert deps["build_gold"] == {"load_targets"}
    assert deps["publish_metric_views"] == {"build_gold"}
    assert "build_gold" in deps["data_quality"]
    assert deps["quality_checks"] >= {"publish_metric_views"}


def test_entrypoint_commands(project_dir):
    spec = importlib.util.spec_from_file_location(
        "ro_entrypoint", project_dir / "src/jobs/entrypoint.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert {"load-targets", "quality-checks"} <= set(module.EXTRA)


def test_reconciliation_checks_are_unique():
    names = [c.name for c in checks.build_checks("dev", "gold")]
    assert len(names) == len(set(names)) >= 10


def test_alerts_resources(project_dir):
    alerts = yaml.safe_load((project_dir / "resources/alerts.yml").read_text("utf-8"))
    for alert in alerts["resources"]["alerts"].values():
        assert alert["evaluation"]["comparison_operator"] == "GREATER_THAN"
        assert "${var.catalog}" in alert["query_text"]
        assert alert["schedule"]["pause_status"] == "${var.alert_pause_status}"


def test_registry_has_four_built_tables_and_rules_for_each(project_dir):
    registry = yaml.safe_load((project_dir / "src/tables/tables.yml").read_text("utf-8"))
    built = {t["name"] for t in registry["tables"]}
    dq = yaml.safe_load((project_dir / "src/quality/dq_checks.yml").read_text("utf-8"))
    assert built <= {t["table"] for t in dq["tables"]}
    assert len(built) == 4


def test_metric_view_count_and_joins(project_dir):
    defs = load_definitions(project_dir / "src/metric_views")
    assert len(defs) == 4
    for d in defs:
        for join in yaml.safe_load(d.yaml_text).get("joins", []):
            assert "on" in join or True in join


def test_dashboard_pages_and_filters(project_dir):
    spec = yaml.safe_load((project_dir / "dashboards/retail_overview.spec.yml").read_text("utf-8"))
    titles = [p["title"] for p in spec["pages"]]
    assert titles == [
        "Overview",
        "Store health",
        "Alerts",
        "Recommendations",
        "P&L",
        "About",
        "Filters",
    ]
    views = {
        d.name: set(measure_names(yaml.safe_load(d.yaml_text)))
        | set(dimension_names(yaml.safe_load(d.yaml_text)))
        for d in load_definitions(project_dir / "src/metric_views")
    }
    for ds in spec["datasets"]:
        if "metric_view" in ds:
            assert ds["metric_view"] in views
    # every empty-able widget dataset says so
    for ds in spec["datasets"]:
        if ds.get("name") in {"alert_list", "rec_replenish", "rec_markdown"}:
            assert "-- verify: may be empty" in ds["sql"]


def test_dashboard_json_is_committed(project_dir):
    path = project_dir / "dashboards/retail_overview.lvdash.json"
    assert json.loads(path.read_text("utf-8"))["pages"]


def test_no_hardcoded_catalog(project_dir):
    for path in (project_dir / "src").rglob("*.sql"):
        assert not re.search(r"\b(dev|prod)\.(gold|silver|semantic)\b", path.read_text("utf-8"))
