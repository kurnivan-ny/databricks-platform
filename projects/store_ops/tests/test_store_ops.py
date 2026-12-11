"""store_ops-specific static checks: dashboard vs metric views, ABAC tags, PII, dependencies,
job order, the labour-cost formula against the simulator and finance."""

import importlib.util
import json
import re

import yaml
from platform_common.bundle import project_jobs
from platform_common.governance import REQUIRED_TAGS
from platform_common.metric_views import dimension_names, measure_names
from platform_common.tables import load_registry

VIEWS = {
    "store_ops_shift_metrics": "fct_store_ops_shift_day",
    "store_ops_staffing_metrics": "fct_store_ops_labour_location_day",
    "store_ops_headcount_metrics": "fct_store_ops_headcount_month",
}
# Gold tables of other projects the store_ops SQL may read: core's store dimension and the sales
# fact (never sales silver).
OTHER_GOLD = {"dim_store", "fct_sales_store_day"}
PII_COLUMNS = ("full_name", "email", "phone", "birth_date")


def metric_view(project_dir, name):
    path = project_dir / "src" / "metric_views" / f"{name}.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def dashboard(project_dir):
    path = project_dir / "dashboards" / "store_ops_overview.lvdash.json"
    return json.loads(path.read_text(encoding="utf-8"))


def entrypoint(project_dir):
    path = project_dir / "src" / "jobs" / "entrypoint.py"
    spec = importlib.util.spec_from_file_location("store_ops_entrypoint", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def code(path):
    """File text without SQL / YAML comment lines."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith(("--", "#")))


def test_every_metric_view_reads_its_fact_and_joins_the_store_dimension(project_dir):
    for name, fact in VIEWS.items():
        spec = metric_view(project_dir, name)
        assert spec["source"].endswith(f".{fact}"), name
        assert [j["source"].rsplit(".", 1)[1] for j in spec["joins"]] == ["dim_store"], name
    assert {p.stem for p in (project_dir / "src" / "metric_views").glob("*.yaml")} == set(VIEWS)


def test_dashboard_fields_exist_in_their_metric_views(project_dir):
    board = dashboard(project_dir)
    dataset_view = {
        d["name"]: d["asset_name"].rsplit(".", 1)[1] for d in board["datasets"] if "asset_name" in d
    }
    assert set(dataset_view.values()) == set(VIEWS)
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
    # SQL datasets may only read the store_ops views and call measures that exist
    for dataset in board["datasets"]:
        sql = "".join(dataset.get("queryLines", []))
        views = set(re.findall(r"\bFROM\s+(store_ops_\w+_metrics)\b", sql))
        assert views <= set(VIEWS), (dataset["name"], views)
        for measure in re.findall(r"MEASURE\((\w+)\)", sql):
            assert any(measure in measure_names(specs[v]) for v in views), (
                dataset["name"],
                measure,
            )


def test_month_filter_leaves_trends_alone(project_dir):
    board = dashboard(project_dir)
    widgets = {i["widget"]["name"]: i["widget"] for p in board["pages"] for i in p["layout"]}
    bound = {q["query"]["datasetName"] for q in widgets["filter_month"]["queries"]}
    assert not {"staff_all_months", "shift_all_months", "head_all_months"} & bound
    params = [
        e for e in widgets["filter_month"]["spec"]["encodings"]["fields"] if "parameterName" in e
    ]
    assert params and all(e["parameterName"] == "period" for e in params)
    assert (
        widgets["sales_per_hour_trend"]["queries"][0]["query"]["datasetName"] == "staff_all_months"
    )


def test_three_content_pages_with_six_cards_each_and_a_global_filters_page(project_dir):
    board = dashboard(project_dir)
    assert [p["name"] for p in board["pages"]] == [
        "labour",
        "attendance",
        "people",
        "about",
        "filters",
    ]
    assert board["pages"][-1]["pageType"] == "PAGE_TYPE_GLOBAL_FILTERS"
    for page in board["pages"][:3]:
        cards = [i for i in page["layout"] if i["widget"]["name"].startswith("kpi_")]
        assert len(cards) == 6, page["name"]
        for item in cards:
            assert item["widget"]["spec"]["encodings"]["target"]["displayName"] == "LY"


def test_region_and_cost_columns_carry_abac_tags(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    tables = {t.name: t for t in registry.tables}
    (r_key, r_value) = next(k for k in REQUIRED_TAGS if k[0] == "row_scope")
    for fact in VIEWS.values():
        assert tables[fact].column_tags["region"] == {r_key: r_value}, fact
    for fact in ("fct_store_ops_shift_day", "fct_store_ops_labour_location_day"):
        tags = tables[fact].column_tags
        assert tags["labour_cost"] == {"sensitivity": "confidential"}
        assert tags["labour_cost_py"] == {"sensitivity": "confidential"}
    assert tables["store_ops_employees"].column_tags["hourly_rate"] == {
        "sensitivity": "confidential"
    }
    # hours and counts stay visible: only money is confidential
    confidential = {
        c
        for t in tables.values()
        for c, tags in t.column_tags.items()
        if tags.get("sensitivity") == "confidential"
    }
    assert confidential == {"hourly_rate", "labour_cost", "labour_cost_py"}


def test_no_personal_data_past_bronze(project_dir):
    """Names, contacts and birth dates stay in the bronze copy of hr.employees."""
    for path in (project_dir / "src").rglob("*"):
        if path.suffix not in {".sql", ".yaml"}:  # SQL logic and metric views
            continue
        for column in PII_COLUMNS:
            assert not re.search(rf"\b{column}\b", code(path)), (path.name, column)
    board = json.dumps(dashboard(project_dir))
    for column in PII_COLUMNS:
        assert column not in board
    gold = [
        t
        for t in load_registry(project_dir / "src" / "tables" / "tables.yml").tables
        if t.layer == "gold"
    ]
    for table in gold:  # gold groups by store, role, day or month: never by employee
        sql = code(project_dir / "src" / "tables" / table.sql)
        for group in re.findall(r"GROUP BY ([^\n)]+)", sql):
            assert "employee_id" not in group, table.name


def test_reads_only_its_own_tables_core_dimensions_and_the_sales_fact(project_dir):
    """Other domains are read only through gold dim_* / fct_* - never their silver."""
    own_gold = {
        t.name
        for t in load_registry(project_dir / "src" / "tables" / "tables.yml").tables
        if t.layer == "gold"
    }
    for sql_file in (project_dir / "src" / "tables").rglob("*.sql"):
        refs = set(re.findall(r"\$\{\w+\}\.\$\{(\w+)\}\.(\w+)", code(sql_file)))
        for schema, table in refs:
            assert table.startswith("store_ops_") or (
                schema == "gold_schema" and (table in OTHER_GOLD or table in own_gold)
            ), (sql_file.name, schema, table)
    assert (project_dir / "src/tables/gold/fct_store_ops_labour_location_day.sql").read_text(
        encoding="utf-8"
    ).count("fct_sales_store_day") >= 1


def test_gold_facts_are_zero_filled_with_last_year(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    gold = {t.name: t for t in registry.tables if t.layer == "gold"}
    assert set(gold) == set(VIEWS.values())
    for name, spec in gold.items():
        assert spec.prior_year and spec.prior_year.columns, name
        sql = (registry.base_dir / spec.sql).read_text(encoding="utf-8")
        if name != "fct_store_ops_labour_location_day":  # built on the zero-filled shift fact
            assert "explode(sequence(" in sql, f"{name} must be zero-filled"
        for column in spec.prior_year.columns:
            assert re.search(rf"AS {column}\b", sql), (name, column)
    # the measures the metric views sum exist in the fact (plain SUM(column) measures)
    for view, fact in VIEWS.items():
        sql = (registry.base_dir / gold[fact].sql).read_text(encoding="utf-8")
        for column in re.findall(r"SUM\((\w+)\)", yaml.dump(metric_view(project_dir, view))):
            if column.endswith("_py"):
                assert column[:-3] in gold[fact].prior_year.columns, (view, column)
            else:
                assert re.search(rf"AS {column}\b", sql), (view, column)


def test_labour_cost_formula_matches_the_simulator(repo_root):
    """The gold cost and the simulator's STAFF expense use one formula: (hours worked +
    0.5 x overtime) x hourly rate, hours = actual end - actual start."""
    simulator = (repo_root / "simulator" / "steps" / "s11_labour.py").read_text(encoding="utf-8")
    assert "cost = (worked + 0.5 * float(overtime)) * float(e.hourly_rate)" in simulator
    assert "worked = (actual_end - actual_start).total_seconds() / 3600" in simulator
    sql = (repo_root / "projects/store_ops/src/tables/gold/fct_store_ops_shift_day.sql").read_text(
        encoding="utf-8"
    )
    assert "SUM((worked_hours + 0.5 * overtime_hours) * rate_per_hour) AS labour_cost" in sql
    assert "timestampdiff(SECOND, sh.actual_start, sh.actual_end) / 3600.0" in sql
    # finance reads this fact, not the booked STAFF rows
    finance = (
        repo_root / "projects/finance/src/tables/gold/fct_finance_store_month.sql"
    ).read_text(encoding="utf-8")
    assert "fct_store_ops_labour_location_day" in finance


def test_job_runs_after_sales_and_before_finance_and_ends_with_the_reconciliation(project_dir):
    job = project_jobs(project_dir)["store_ops_daily"]
    assert job["schedule"]["quartz_cron_expression"] == "0 20 6 * * ?"
    last = job["tasks"][-1]
    assert last["task_key"] == "quality_checks"
    assert last["spark_python_task"]["parameters"][0] == "quality-checks"
    module = entrypoint(project_dir)
    assert module.PROJECT == "store_ops" and "quality-checks" in module.EXTRA

    def minutes(name):
        cron = project_jobs(project_dir.parent / name)[f"{name}_daily"]["schedule"]
        _, minute, hour, *_ = cron["quartz_cron_expression"].split()
        return int(hour) * 60 + int(minute)

    assert minutes("sales") < minutes("store_ops") < minutes("finance")


def test_quality_checks_cover_every_fact_and_use_the_given_schemas(project_dir):
    checks = entrypoint(project_dir).build_checks("prod", "silver", "gold")
    names = [c.name for c in checks]
    assert len(set(names)) == len(names)
    for fact in VIEWS.values():
        assert f"{fact}_not_empty" in names
    assert all("`prod`.`gold`." in c.sql for c in checks if "not_empty" in c.name)
    silver_checks = [
        c for c in checks if c.name.endswith("matches_silver") or "match_silver" in c.name
    ]
    assert len(silver_checks) >= 3
    assert all("`prod`.`silver`." in c.sql for c in silver_checks)
    # sales are read from the sales fact, never silver
    assert not any("`prod`.`silver`.`sales_" in c.sql for c in checks)


def test_source_is_the_hr_schema_with_the_neon_scope(project_dir):
    sources = yaml.safe_load((project_dir / "src/ingestion/sources.yml").read_text("utf-8"))
    assert sources["source"]["schema"] == "hr"
    assert sources["source"]["system"] == "neon_pos"
    assert sources["source"]["watermark_lag_minutes"] == 10
    loads = {t["target"]: (t["load"], t["watermark"]) for t in sources["tables"]}
    assert loads == {
        "store_ops_employees": ("update", "updated_at"),
        "store_ops_shifts": ("update", "updated_at"),
        "store_ops_trainings": ("append", "created_at"),
    }


def test_silver_quarantines_bad_rows_and_drops_personal_columns(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    silver = {t.name: t for t in registry.tables if t.layer == "silver"}
    assert set(silver) == {"store_ops_employees", "store_ops_shifts", "store_ops_trainings"}
    assert {"known_status", "worked_has_actual_times"} <= set(
        silver["store_ops_shifts"].expect_or_drop
    )
    assert "positive_rate" in silver["store_ops_employees"].expect_or_drop
