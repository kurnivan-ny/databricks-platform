"""Forecasting static checks: job, configs, metric views, dashboard, governance, KPI catalog."""

import importlib.util
import json
import re

import pytest
import yaml
from forecasting import pipeline, tables
from platform_common import job_entrypoint
from platform_common.dq import load_dq_config, validate_dq_config
from platform_common.governance import REQUIRED_TAGS
from platform_common.metric_views import (
    dimension_names,
    load_definitions,
    load_plain_views,
    measure_names,
    validate_spec,
)

VIEWS = {
    "forecast_accuracy_metrics": "fct_forecasting_accuracy_week",
    "forecast_outlook_metrics": "fct_forecasting_week",
}
VALUES = {
    "catalog": "dev",
    "bronze_schema": "bronze",
    "silver_schema": "silver",
    "gold_schema": "gold",
    "ops_schema": "ops",
    "semantic_schema": "semantic",
}


def job(project_dir):
    path = project_dir / "resources" / "job.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["resources"]["jobs"][
        "forecasting_weekly"
    ]


def entrypoint(project_dir):
    path = project_dir / "src" / "jobs" / "entrypoint.py"
    spec = importlib.util.spec_from_file_location("forecasting_entrypoint", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def metric_view(project_dir, name):
    path = project_dir / "src" / "metric_views" / f"{name}.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


# ------------------------------------------------------------------ job


def test_the_job_is_weekly_and_runs_the_loop_in_order(project_dir):
    spec = job(project_dir)
    assert spec["schedule"]["quartz_cron_expression"] == "0 0 8 ? * MON"
    assert spec["max_concurrent_runs"] == 1
    graph = {t["task_key"]: [d["task_key"] for d in t.get("depends_on", [])] for t in spec["tasks"]}
    assert graph == {
        "build_features": [],
        "train": ["build_features"],
        "score": ["train"],
        "evaluate": ["score"],
        "data_quality": ["evaluate"],
        "publish_metric_views": ["evaluate"],
        "quality_checks": ["data_quality", "publish_metric_views"],
    }
    assert {p["name"]: p["default"] for p in spec["parameters"]} == {"full_refresh": "false"}
    refresh = "--full-refresh={{job.parameters.full_refresh}}"
    tasks = {
        t["task_key"] for t in spec["tasks"] if refresh in t["spark_python_task"]["parameters"]
    }
    assert tasks == {"train", "score"}


def test_ml_tasks_get_scikit_learn_and_mlflow_and_the_rest_do_not(project_dir):
    spec = job(project_dir)
    environments = {e["environment_key"]: e["spec"] for e in spec["environments"]}
    deps = " ".join(environments["ml"]["dependencies"])
    assert "scikit-learn" in deps and "mlflow" in deps
    assert "dependencies" not in environments["default"]
    by_task = {t["task_key"]: t["environment_key"] for t in spec["tasks"]}
    assert by_task["train"] == by_task["score"] == "ml"
    assert by_task["data_quality"] == "dqx"
    assert by_task["build_features"] == by_task["evaluate"] == "default"


def test_every_task_uses_a_known_entrypoint_command(project_dir):
    module = entrypoint(project_dir)
    assert module.PROJECT == "forecasting"
    commands = {**job_entrypoint.COMMANDS, **module.EXTRA}
    for task in job(project_dir)["tasks"]:
        params = task["spark_python_task"]["parameters"]
        assert task["spark_python_task"]["python_file"] == "../src/jobs/entrypoint.py"
        assert params[0] in commands, task["task_key"]
        argv = [re.sub(r"\$\{[^}]+\}", "dev", p) for p in params]
        argv = [re.sub(r"\{\{[^}]+\}\}", "false", p) for p in argv]
        args = job_entrypoint.parse_args("forecasting", argv, commands)
        assert args.catalog == "dev"


def test_bundle_declares_every_variable_the_job_and_dashboard_use(project_dir):
    bundle = yaml.safe_load((project_dir / "databricks.yml").read_text(encoding="utf-8"))
    used = {
        name
        for path in [project_dir / "databricks.yml", *(project_dir / "resources").glob("*.yml")]
        for name in re.findall(r"\$\{var\.([A-Za-z_]\w*)\}", path.read_text(encoding="utf-8"))
    }
    assert used <= set(bundle["variables"])
    prod_job = bundle["targets"]["prod"]["resources"]["jobs"]["forecasting_weekly"]
    assert prod_job["email_notifications"] == {"on_failure": ["${workspace.current_user.userName}"]}


def test_config_loads_and_unknown_keys_are_rejected(project_dir, tmp_path):
    config = pipeline.load_config(project_dir / "src" / "config.yml")
    assert config.horizons == [1, 2, 3, 4] and config.alias == "champion"
    assert config.experiment.format(catalog="dev").startswith("/Shared/")
    bad = tmp_path / "bad.yml"
    bad.write_text("horizon_weeks: 4\nsurprise: 1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unknown keys"):
        pipeline.load_config(bad)


def test_daily_demand_sql_joins_category_and_adds_store_lost_units_only():
    sql = pipeline.daily_demand_sql(pipeline.Names("dev", "silver", "gold"))
    assert "`dev`.`gold`.`fct_sales_product_day`" in sql
    assert "`dev`.`gold`.`fct_inventory_loss_day`" in sql
    assert "`dev`.`gold`.`dim_product`" in sql and "p.is_current" in sql
    assert "'STORE'" in sql and "lost_units > 0" in sql
    assert "COALESCE(p.category, 'Unknown')" in sql


def test_checks_cover_the_requested_cases_and_hardcode_no_catalog(project_dir):
    names = pipeline.Names("dev", "silver", "gold")
    checks = {c.name: c for c in pipeline.build_checks(names)}
    assert {
        "forecast_next_weeks_not_empty",
        "no_negative_forecasts",
        "accuracy_covers_last_closed_week",
        "accuracy_matches_actuals",
        "series_match_sales",
    } <= set(checks)
    assert all("`dev`.`gold`" in c.sql or "`dev`.`silver`" in c.sql for c in checks.values())
    assert "fct_sales_product_day" in checks["series_match_sales"].sql
    assert "fct_inventory_loss_day" in checks["series_match_sales"].sql
    for path in (project_dir / "src").rglob("*.sql"):
        assert not re.search(r"\b(dev|prod)\.(silver|gold)\b", path.read_text(encoding="utf-8"))


# ------------------------------------------------------------------ DQ, views, tags


def test_dq_rules_are_valid_and_cover_both_facts(project_dir):
    config = load_dq_config(project_dir / "src" / "quality" / "dq_checks.yml", VALUES)
    assert validate_dq_config(config) == []
    assert {t.table for t in config.tables} == {
        "fct_forecasting_week",
        "fct_forecasting_accuracy_week",
    }


def test_metric_views_are_valid_stars_over_the_forecast_facts(project_dir):
    directory = project_dir / "src" / "metric_views"
    assert {d.name for d in load_definitions(directory)} == set(VIEWS)
    for name, fact in VIEWS.items():
        spec = metric_view(project_dir, name)
        assert validate_spec(spec) == []
        assert spec["source"].endswith(f".{fact}")
        assert [j["source"].rsplit(".", 1)[1] for j in spec["joins"]] == ["dim_store"]
        assert all(isinstance(j.get("on"), str) for j in spec["joins"])  # "on", not boolean True
    assert [name for name, _ in load_plain_views(directory)] == ["forecasting_data_coverage"]


def test_joins_use_the_quoted_on_key(project_dir):
    for name in VIEWS:
        text = (project_dir / "src" / "metric_views" / f"{name}.yaml").read_text(encoding="utf-8")
        assert '"on":' in text and "\n    on:" not in text


def test_kpis_of_the_forecast_are_in_the_catalog_and_the_views(repo_root):
    catalog = yaml.safe_load((repo_root / "catalog" / "kpis.yml").read_text(encoding="utf-8"))
    kpis = {k["name"]: k for k in catalog["kpis"] if k["domain"] == "forecasting"}
    assert {"forecast_units", "forecast_mape", "forecast_bias", "forecast_accuracy"} <= set(kpis)
    assert kpis["forecast_mape"]["target"] == 0.25 and kpis["forecast_accuracy"]["target"] == 0.75
    for kpi in kpis.values():
        assert kpi["status"] == "existing"


def test_region_columns_are_row_scope_tagged_so_governance_can_grant_the_views():
    (region_pattern,) = REQUIRED_TAGS[("row_scope", "region")]
    for definition in (tables.FORECAST, tables.ACCURACY):
        regions = [c for c in definition.column_names if c.lower() == region_pattern]
        assert regions == ["region"]
        assert ("region", {"row_scope": "region"}) in definition.tags
    # gold holds no cost column: nothing here needs the confidential mask
    for definition in tables.ALL_TABLES:
        assert not [c for c in definition.column_names if c.startswith("cogs")]


# ------------------------------------------------------------------ dashboard


def test_dashboard_fields_exist_in_their_metric_views(project_dir):
    board = json.loads(
        (project_dir / "dashboards" / "demand_forecast.lvdash.json").read_text(encoding="utf-8")
    )
    dataset_view = {
        d["name"]: d["asset_name"].rsplit(".", 1)[1] for d in board["datasets"] if "asset_name" in d
    }
    assert set(dataset_view.values()) <= set(VIEWS)
    specs = {name: metric_view(project_dir, name) for name in VIEWS}
    for page in board["pages"]:
        for item in page["layout"]:
            for query in item["widget"].get("queries", []):
                view = dataset_view.get(query["query"]["datasetName"])
                if view is None:
                    continue
                for field in query["query"].get("fields", []):
                    expr = field["expression"]
                    measure = re.fullmatch(r"MEASURE\(`(\w+)`\)", expr)
                    if measure:
                        assert measure.group(1) in measure_names(specs[view]), (view, expr)
                    else:
                        assert expr.strip("`") in dimension_names(specs[view]), (view, expr)
    for dataset in board["datasets"]:
        sql = "".join(dataset.get("queryLines", []))
        views = set(re.findall(r"\bFROM\s+(forecast_\w+_metrics)\b", sql))
        assert views <= set(VIEWS), (dataset["name"], views)
        for measure in re.findall(r"MEASURE\((\w+)\)", sql):
            assert any(measure in measure_names(specs[v]) for v in views), (
                dataset["name"],
                measure,
            )


def test_dashboard_has_the_sales_design_pages_and_a_global_filters_page(project_dir):
    board = json.loads(
        (project_dir / "dashboards" / "demand_forecast.lvdash.json").read_text(encoding="utf-8")
    )
    pages = {p["displayName"]: p for p in board["pages"]}
    assert list(pages) == ["Overview", "Forecast quality", "Next weeks", "About", "Filters"]
    assert pages["Filters"]["pageType"] == "PAGE_TYPE_GLOBAL_FILTERS"
    overview = pages["Overview"]["layout"]
    kpis = [w for w in overview if w["widget"]["name"].startswith("kpi_")]
    assert len(kpis) == 6
    assert all("target" in k["widget"]["spec"]["encodings"] for k in kpis)
    # every SQL parameter used in a dataset is declared on it
    for dataset in board["datasets"]:
        sql = "".join(dataset.get("queryLines", []))
        used = set(re.findall(r"(?<=[ (]):([a-z_]+)\b", sql))
        declared = {p["keyword"] for p in dataset.get("parameters", [])}
        assert used == declared, dataset["name"]


def test_horizon_defaults_to_one_week_ahead_so_weeks_are_not_counted_twice(project_dir):
    board = json.loads(
        (project_dir / "dashboards" / "demand_forecast.lvdash.json").read_text(encoding="utf-8")
    )
    filters = next(p for p in board["pages"] if p["displayName"] == "Filters")
    horizon = next(w for w in filters["layout"] if w["widget"]["name"] == "filter_horizon")
    selection = horizon["widget"]["spec"]["selection"]["defaultSelection"]
    assert selection["values"]["values"] == [{"value": "+1 wk"}]
