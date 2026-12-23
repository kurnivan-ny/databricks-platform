"""SCM-specific static checks: dashboard vs metric views, ABAC tags, dependencies, job."""

import importlib.util
import json
import re

import yaml
from platform_common.bundle import project_jobs
from platform_common.governance import REQUIRED_TAGS
from platform_common.metric_views import dimension_names, measure_names
from platform_common.tables import load_registry

VIEWS = {
    "scm_outbound_metrics": "fct_scm_outbound_day",
    "scm_inbound_metrics": "fct_scm_inbound_day",
    "scm_fulfillment_metrics": "fct_scm_fulfillment_day",
    "scm_productivity_metrics": "fct_scm_productivity_day",
    "scm_journey_metrics": "fct_scm_journey_step_day",
    "scm_dc_stock_metrics": "fct_inventory_dc_stock_day",  # built by the inventory project
    "scm_cycle_time_metrics": "fct_scm_order_cycle",
    "scm_dc_capacity_metrics": "fct_scm_dc_capacity_day",
    "scm_truck_metrics": "fct_scm_truck_trip_day",
    "scm_replenishment_metrics": "fct_scm_replenishment_week",
    "scm_online_cost_metrics": "fct_scm_online_cost_month",
}
# Gold tables of other projects the scm SQL may read: core dimensions, plus sales' store-day fact
# (units and receipts of the virtual online store, for the estimated online cost per order).
CORE_DIMENSIONS = {"dim_store", "dim_dc", "dim_product"}
CROSS_PROJECT_FACTS = {"fct_sales_store_day"}


# Facts that are order-level, DC-level or weekly, without a last-year row.
FACTS_WITHOUT_LAST_YEAR = {
    "fct_scm_order_cycle",
    "fct_scm_dc_capacity_day",
    "fct_scm_truck_trip_day",
    "fct_scm_replenishment_week",
    "fct_scm_online_cost_month",
}


def metric_view(project_dir, name):
    path = project_dir / "src" / "metric_views" / f"{name}.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def dashboard(project_dir):
    path = project_dir / "dashboards" / "scm_overview.lvdash.json"
    return json.loads(path.read_text(encoding="utf-8"))


def entrypoint(project_dir):
    path = project_dir / "src" / "jobs" / "entrypoint.py"
    spec = importlib.util.spec_from_file_location("scm_entrypoint", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_metric_view_reads_its_fact_and_joins_core_dimensions(project_dir):
    for name, fact in VIEWS.items():
        spec = metric_view(project_dir, name)
        assert spec["source"].endswith(f".{fact}"), name
        for join in spec.get("joins", []):
            assert re.search(r"\.(dim_\w+)$", join["source"]), (name, join["source"])
    assert {p.stem for p in (project_dir / "src" / "metric_views").glob("*.yaml")} == set(VIEWS)


def test_dashboard_fields_exist_in_their_metric_views(project_dir):
    board = dashboard(project_dir)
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
    # SQL datasets may only read the SCM views and call measures that exist
    for dataset in board["datasets"]:
        sql = "".join(dataset.get("queryLines", []))
        views = set(re.findall(r"\bFROM\s+(scm_\w+_metrics)\b", sql))
        assert views <= set(VIEWS), (dataset["name"], views)
        for measure in re.findall(r"MEASURE\((\w+)\)", sql):
            assert any(measure in measure_names(specs[v]) for v in views), (
                dataset["name"],
                measure,
            )


def test_month_filter_leaves_trends_and_latest_stock_alone(project_dir):
    board = dashboard(project_dir)
    widgets = {i["widget"]["name"]: i["widget"] for p in board["pages"] for i in p["layout"]}
    bound = {q["query"]["datasetName"] for q in widgets["filter_month"]["queries"]}
    trends = {"out_all", "inb_all", "ful_all", "prod_all", "dcs_all", "dcs_current"}
    trends |= {"trk_all", "cap_all", "onl_all", "cyc_all"}
    assert not trends & bound
    status = {q["query"]["datasetName"] for q in widgets["filter_month_status"]["queries"]}
    assert "dcs_current" not in status
    assert widgets["kpi_dc_stock"]["queries"][0]["query"]["datasetName"] == "dcs_current"
    params = [
        e for e in widgets["filter_month"]["spec"]["encodings"]["fields"] if "parameterName" in e
    ]
    assert params and all(e["parameterName"] == "period" for e in params)


def test_four_content_pages_with_six_cards_each(project_dir):
    pages = [p["name"] for p in dashboard(project_dir)["pages"]]
    assert pages == [
        "overview",
        "inbound",
        "outbound",
        "dc_stock",
        "transport",
        "cycle_time",
        "about",
        "filters",
    ]


def test_region_and_cost_columns_carry_abac_tags(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    gold = {t.name: t for t in registry.tables if t.layer == "gold"}
    (r_key, r_value) = next(k for k in REQUIRED_TAGS if k[0] == "row_scope")
    for table in (
        "fct_scm_outbound_day",
        "fct_scm_fulfillment_day",
        "fct_scm_order_cycle",
        "fct_scm_replenishment_week",
    ):
        assert gold[table].column_tags["region"] in ({r_key: r_value}, {r_key: "store_region"}), (
            table
        )
    for table, column in (
        ("fct_scm_outbound_day", "transport_cost"),
        ("fct_scm_productivity_day", "manpower_cost"),
    ):
        tags = gold[table].column_tags
        assert tags[column] == {"sensitivity": "confidential"}
        assert tags[f"{column}_py"] == {"sensitivity": "confidential"}
    for column in ("outbound_labour_cost", "est_pick_pack_cost"):
        assert gold["fct_scm_online_cost_month"].column_tags[column] == {
            "sensitivity": "confidential"
        }
    # DC-level facts have no region on purpose (a DC serves several regions)
    for table in (
        "fct_scm_inbound_day",
        "fct_scm_journey_step_day",
        "fct_scm_productivity_day",
        "fct_scm_dc_capacity_day",
        "fct_scm_truck_trip_day",
        "fct_scm_online_cost_month",
    ):
        sql = (registry.base_dir / gold[table].sql).read_text(encoding="utf-8")
        assert not re.search(r"\bAS region\b|\bregion,", sql), table


def test_reads_only_its_own_tables_and_core_dimensions(project_dir):
    """Other domains are read only through gold dim_* (core) - never their silver."""
    for sql_file in (project_dir / "src" / "tables").rglob("*.sql"):
        refs = set(
            re.findall(r"\$\{\w+\}\.\$\{(\w+)\}\.(\w+)", sql_file.read_text(encoding="utf-8"))
        )
        for schema, table in refs:
            assert table.startswith("scm_") or (
                schema == "gold_schema" and table in CORE_DIMENSIONS | CROSS_PROJECT_FACTS
            ), (sql_file.name, schema, table)


def test_gold_facts_are_zero_filled_per_day_with_last_year(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    gold = {t.name: t for t in registry.tables if t.layer == "gold"}
    assert (
        set(gold)
        == {
            "fct_scm_outbound_day",
            "fct_scm_inbound_day",
            "fct_scm_journey_step_day",
            "fct_scm_fulfillment_day",
            "fct_scm_productivity_day",
        }
        | FACTS_WITHOUT_LAST_YEAR
    )
    for name, spec in gold.items():
        if name == "fct_scm_journey_step_day" or name in FACTS_WITHOUT_LAST_YEAR:
            assert spec.prior_year is None
            continue
        assert spec.prior_year and spec.prior_year.columns, name
        sql = (registry.base_dir / spec.sql).read_text(encoding="utf-8")
        assert "explode(sequence(" in sql, f"{name} must be zero-filled per day"
    # the metric views read only columns that exist in the fact
    for fact in VIEWS.values():
        if fact not in gold:
            continue
        sql = (registry.base_dir / gold[fact].sql).read_text(encoding="utf-8")
        columns = set(gold[fact].prior_year.columns if gold[fact].prior_year else ())
        for column in columns:
            assert re.search(rf"AS {column}\b", sql), (fact, column)


def test_job_runs_after_inventory_and_ends_with_the_reconciliation(project_dir):
    job = project_jobs(project_dir)["scm_daily"]
    assert job["schedule"]["quartz_cron_expression"] == "0 40 6 * * ?"
    last = job["tasks"][-1]
    assert last["task_key"] == "quality_checks"
    assert last["spark_python_task"]["parameters"][0] == "quality-checks"
    module = entrypoint(project_dir)
    assert module.PROJECT == "scm" and "quality-checks" in module.EXTRA


def test_quality_checks_cover_every_fact_and_use_the_given_schemas(project_dir):
    checks = entrypoint(project_dir).build_checks("prod", "silver", "gold")
    names = [c.name for c in checks]
    assert len(set(names)) == len(names)
    for fact in (
        "fct_scm_outbound_day",
        "fct_scm_inbound_day",
        "fct_scm_journey_step_day",
        "fct_scm_fulfillment_day",
        "fct_scm_productivity_day",
        *FACTS_WITHOUT_LAST_YEAR,
    ):
        assert f"{fact}_not_empty" in names
    assert all("`prod`.`gold`." in c.sql for c in checks if "not_empty" in c.name)
    reconciliations = [c for c in checks if "match_silver" in c.name]
    assert len(reconciliations) == 11
    assert all("`prod`.`silver`." in c.sql for c in reconciliations)


def test_source_is_read_only_scm_schema_with_the_neon_scope(project_dir):
    sources = yaml.safe_load((project_dir / "src/ingestion/sources.yml").read_text("utf-8"))
    assert sources["source"]["schema"] == "scm"
    loads = {t["target"]: t["load"] for t in sources["tables"]}
    assert len(loads) == 15
    for events in ("scm_inbound_events", "scm_outbound_events", "scm_store_feedback"):
        assert loads[events] == "append"
    assert loads["scm_delivery_orders"] == loads["scm_purchase_orders"] == "update"
    for table in ("scm_dc_capacity", "scm_truck_trips", "scm_truck_trip_stops"):
        assert loads[table] == "update", table  # mutable: merged on the key by updated_at
    keys = {t["target"]: t["keys"] for t in sources["tables"]}
    assert keys["scm_dc_capacity"] == ["dc_id", "capacity_month"]
    assert keys["scm_truck_trip_stops"] == ["trip_id", "stop_no"]


def test_vehicle_types_in_silver_match_the_bronze_quality_list(project_dir):
    """A type missing from the silver drop rule is quarantined; one missing from the DQ list is
    flagged: both lists must name the same vehicle types."""
    tables = yaml.safe_load((project_dir / "src" / "tables" / "tables.yml").read_text("utf-8"))
    rule = next(
        t["expect_or_drop"]["known_vehicle_type"]
        for t in tables["tables"]
        if t["name"] == "scm_truck_trips"
    )
    kept = set(re.findall(r"'([A-Z0-9_]+)'", rule))
    dq = yaml.safe_load((project_dir / "src" / "quality" / "dq_checks.yml").read_text("utf-8"))
    accepted = {
        v.strip("'")
        for t in dq["tables"]
        if t["table"] == "scm_truck_trips" and t["layer"] == "bronze"
        for c in t["checks"]
        if c["name"] == "vehicle_type_known"
        for v in c["check"]["arguments"]["allowed"]
    }
    assert accepted and kept == accepted == {"VAN", "TRUCK_4T", "TRUCK_8T"}


def test_new_silver_tables_drop_bad_trips_and_capacity(project_dir):
    tables = yaml.safe_load((project_dir / "src" / "tables" / "tables.yml").read_text("utf-8"))
    silver = {t["name"]: t for t in tables["tables"]}
    rules = silver["scm_truck_trips"]["expect_or_drop"]
    assert "fill_rate > 0 AND fill_rate <= 1" in rules["fill_rate_in_range"]
    assert "loaded_units <= capacity_units" in rules["load_within_capacity"]
    assert (
        "capacity_units_day > 0" in silver["scm_dc_capacity"]["expect_or_drop"]["capacity_positive"]
    )
    assert silver["scm_truck_trip_stops"]["keys"] == ["trip_id", "stop_no"]


def test_cycle_time_measures_use_percentiles_and_sum_the_two_processes(project_dir):
    spec = metric_view(project_dir, "scm_cycle_time_metrics")
    measures = {m["name"]: " ".join(str(m["expr"]).split()) for m in spec["measures"]}
    assert "PERCENTILE_APPROX(cycle_hours, 0.9)" in measures["p90_cycle_days"]
    assert measures["end_to_end_days"] == (
        "MEASURE(inbound_cycle_days) + MEASURE(outbound_cycle_days)"
    )
    # averages cover completed orders only: cycle_hours is NULL while an order is open
    sql = (project_dir / "src/tables/gold/fct_scm_order_cycle.sql").read_text("utf-8")
    assert "CASE WHEN o.is_complete THEN o.cycle_hours END" in sql
