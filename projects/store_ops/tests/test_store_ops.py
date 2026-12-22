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
    # phase 13.7
    "store_ops_staffing_hour_metrics": "fct_store_ops_staffing_hour",
    "store_ops_audit_metrics": "fct_store_ops_audit_month",
    "store_ops_safety_metrics": "fct_store_ops_safety_month",
    "store_ops_safety_mix_metrics": "fct_store_ops_safety_type_month",
    "store_ops_cash_metrics": "fct_store_ops_cash_cashier_month",
}
# The safety views carry the store or DC name themselves (location_name), so they join nothing.
NO_JOIN_VIEWS = {"store_ops_safety_metrics", "store_ops_safety_mix_metrics"}
PHASE_13_7_FACTS = {fact for view, fact in list(VIEWS.items())[3:]}
# Gold tables of other projects the store_ops SQL may read: core's dimensions and the sales facts
# (store day, store hour, void per cashier; never sales silver).
OTHER_GOLD = {
    "dim_store",
    "dim_dc",
    "fct_sales_store_day",
    "fct_sales_store_hour",
    "fct_sales_void_cashier_day",
}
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
        joins = [j["source"].rsplit(".", 1)[1] for j in spec.get("joins", [])]
        assert joins == ([] if name in NO_JOIN_VIEWS else ["dim_store"]), name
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
    trends = {"staff_all_months", "shift_all_months", "head_all_months"}
    assert not (trends | {"hr_all", "aud_all", "saf_all", "csh_all"}) & bound
    params = [
        e for e in widgets["filter_month"]["spec"]["encodings"]["fields"] if "parameterName" in e
    ]
    assert params and all(e["parameterName"] == "period" for e in params)
    assert (
        widgets["sales_per_hour_trend"]["queries"][0]["query"]["datasetName"] == "staff_all_months"
    )


def test_six_content_pages_with_six_cards_each_and_a_global_filters_page(project_dir):
    board = dashboard(project_dir)
    assert [p["name"] for p in board["pages"]] == [
        "labour",
        "attendance",
        "people",
        "staffing_hour",
        "audits_safety",
        "cash",
        "about",
        "filters",
    ]
    assert board["pages"][-1]["pageType"] == "PAGE_TYPE_GLOBAL_FILTERS"
    for page in board["pages"][:6]:
        cards = [i for i in page["layout"] if i["widget"]["name"].startswith("kpi_")]
        assert len(cards) == 6, page["name"]
        labels = {i["widget"]["spec"]["encodings"]["target"]["displayName"] for i in cards}
        if page["name"] in {"labour", "attendance", "people"}:
            assert labels == {"LY"}, page["name"]
        else:  # phase 13.7 pages: last year, or a placeholder target or standard
            assert labels <= {"LY", "Target", "Standard", "Required", "Reference"}, page["name"]


def test_region_and_cost_columns_carry_abac_tags(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    tables = {t.name: t for t in registry.tables}
    (r_key, r_value) = next(k for k in REQUIRED_TAGS if k[0] == "row_scope")
    for fact in VIEWS.values():
        assert tables[fact].column_tags["region"] in ({r_key: r_value}, {r_key: "store_region"}), (
            fact
        )
    for fact in ("fct_store_ops_shift_day", "fct_store_ops_labour_location_day"):
        tags = tables[fact].column_tags
        assert tags["labour_cost"] == {"sensitivity": "confidential"}
        assert tags["labour_cost_py"] == {"sensitivity": "confidential"}
    assert tables["store_ops_employees"].column_tags["hourly_rate"] == {
        "sensitivity": "confidential"
    }
    # hours, counts and voids stay visible: only money is confidential
    confidential = {
        c
        for t in tables.values()
        for c, tags in t.column_tags.items()
        if tags.get("sensitivity") == "confidential"
    }
    cash = {
        "cash_expected",
        "cash_counted",
        "cash_difference",
        "cash_abs_difference",
        "cash_short_amount",
        "cash_over_amount",
    }
    assert confidential == {"hourly_rate", "labour_cost", "labour_cost_py"} | cash | {
        "expected_cash",
        "counted_cash",
        "difference",
    }
    for column in cash:  # the ABAC check must demand a tag for every cash amount
        assert any(
            re.fullmatch(p.replace("%", ".*"), column)
            for p in REQUIRED_TAGS[("sensitivity", "confidential")]
        ), column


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
    # phase 13.7: hour, cashier and type facts have no last year; audits are one row per audit
    # (a missing month has no row); safety is zero-filled per location and month
    no_last_year = {
        "fct_store_ops_staffing_hour",
        "fct_store_ops_safety_type_month",
        "fct_store_ops_cash_cashier_month",
    }
    for name, spec in gold.items():
        sql = (registry.base_dir / spec.sql).read_text(encoding="utf-8")
        if name in no_last_year:
            assert spec.prior_year is None, name
            continue
        assert spec.prior_year and spec.prior_year.columns, name
        if name not in {"fct_store_ops_labour_location_day", "fct_store_ops_audit_month"}:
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
        "store_ops_store_audits": ("append", "created_at"),
        "store_ops_safety_incidents": ("append", "created_at"),
        "store_ops_cash_counts": ("append", "created_at"),
    }
    # cash counts live in the pos schema (sales' source schema); store_ops owns the KPI, so it is
    # the only table with a schema override, and sales does not ingest it
    overrides = {t["target"]: t["schema"] for t in sources["tables"] if "schema" in t}
    assert overrides == {"store_ops_cash_counts": "pos"}
    sales = yaml.safe_load(
        (project_dir.parent / "sales/src/ingestion/sources.yml").read_text("utf-8")
    )
    assert "cash_counts" not in {t["source"] for t in sales["tables"]}
    keys = {t["target"]: t["keys"] for t in sources["tables"]}
    assert keys["store_ops_cash_counts"] == ["store_id", "business_date", "cashier_id"]
    assert keys["store_ops_store_audits"] == ["store_id", "audit_month", "audit_type"]


def test_silver_quarantines_bad_rows_and_drops_personal_columns(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    silver = {t.name: t for t in registry.tables if t.layer == "silver"}
    assert set(silver) == {
        "store_ops_employees",
        "store_ops_shifts",
        "store_ops_trainings",
        "store_ops_store_audits",
        "store_ops_safety_incidents",
        "store_ops_cash_counts",
    }
    assert {"known_status", "worked_has_actual_times"} <= set(
        silver["store_ops_shifts"].expect_or_drop
    )
    assert "positive_rate" in silver["store_ops_employees"].expect_or_drop


def _bronze_list(project_dir, table, check):
    dq = yaml.safe_load((project_dir / "src" / "quality" / "dq_checks.yml").read_text("utf-8"))
    return {
        v.strip("'")
        for t in dq["tables"]
        if t["table"] == table and t["layer"] == "bronze"
        for c in t["checks"]
        if c["name"] == check
        for v in c["check"]["arguments"]["allowed"]
    }


def _silver_list(project_dir, table, rule):
    tables = yaml.safe_load((project_dir / "src" / "tables" / "tables.yml").read_text("utf-8"))
    expr = next(t["expect_or_drop"][rule] for t in tables["tables"] if t["name"] == table)
    return set(re.findall(r"'([A-Z0-9_]+)'", expr))


def test_value_lists_in_silver_match_the_bronze_quality_lists(project_dir):
    """A value missing from the silver drop rule is quarantined; one missing from the DQ list is
    flagged: both lists must name the same values."""
    cases = [
        ("store_ops_store_audits", "known_audit_type", "audit_type_known"),
        ("store_ops_safety_incidents", "known_location_type", "location_type_known"),
        ("store_ops_safety_incidents", "known_incident_type", "incident_type_known"),
        ("store_ops_safety_incidents", "known_severity", "severity_known"),
    ]
    for table, rule, check in cases:
        kept = _silver_list(project_dir, table, rule)
        assert kept and kept == _bronze_list(project_dir, table, check), (table, rule)
    assert _silver_list(project_dir, "store_ops_safety_incidents", "known_severity") == {
        "NEAR_MISS",
        "MINOR",
        "MODERATE",
        "SEVERE",
    }


def test_new_silver_rules_cover_score_range_lost_time_and_cash_identities(project_dir):
    tables = yaml.safe_load((project_dir / "src" / "tables" / "tables.yml").read_text("utf-8"))
    silver = {t["name"]: t for t in tables["tables"]}
    audits = silver["store_ops_store_audits"]["expect_or_drop"]
    assert audits["score_in_range"] == "score BETWEEN 0 AND 100"
    assert "failed_items <= checklist_items" in audits["failed_within_checklist"]
    incidents = silver["store_ops_safety_incidents"]["expect_or_drop"]
    assert incidents["lost_time_not_negative"] == "lost_time_hours >= 0"
    cash = silver["store_ops_cash_counts"]["expect_or_drop"]
    assert "counted_cash - expected_cash" in cash["difference_is_counted_minus_expected"]
    assert "opening_float + cash_sales - cash_refunds" in cash["expected_adds_up"]
    assert silver["store_ops_cash_counts"]["keys"] == ["store_id", "business_date", "cashier_id"]


def test_phase_13_7_reconciliations_cover_every_new_source(project_dir):
    checks = {c.name: c.sql for c in entrypoint(project_dir).build_checks("prod", "silver", "gold")}
    for name in (
        "audits_match_silver",
        "safety_month_matches_silver",
        "safety_type_month_matches_silver",
        "cash_counts_match_silver",
    ):
        assert "`prod`.`silver`.`store_ops_" in checks[name], name
    assert (
        "cash_counted) - SUM(cash_expected)" in checks["cash_difference_is_counted_minus_expected"]
    )
    # till voids and receipts per hour are checked against the sales facts, never sales silver
    assert "fct_sales_void_cashier_day" in checks["cash_voids_match_sales_fact"]
    assert "fct_sales_store_hour" in checks["staffing_hour_receipts_match_sales_fact"]
    assert "GREATEST(1.0, transactions / 1.2)" in checks["staffing_hour_receipts_match_sales_fact"]
    assert "safety_hours_match_shift_fact" in checks


def test_staffing_standard_is_one_constant_in_sql_view_and_catalog(project_dir, repo_root):
    sql = (project_dir / "src/tables/gold/fct_store_ops_staffing_hour.sql").read_text("utf-8")
    assert "GREATEST(1.0, h.transactions / 1.2) AS required_staff_hours" in sql
    assert "c.scheduled_staff_hours > 1.5 * c.required_staff_hours" in sql
    view = metric_view(project_dir, "store_ops_staffing_hour_metrics")
    targets = {m["name"]: m["expr"] for m in view["measures"]}
    assert targets["receipts_per_staff_hour_standard"] == "MAX(1.2)"
    catalog = yaml.safe_load((repo_root / "catalog" / "kpis.yml").read_text("utf-8"))
    standard = next(k for k in catalog["kpis"] if k["name"] == "receipts_per_staff_hour")
    assert standard["target"] == 1.2


def test_safety_rate_uses_store_incidents_over_store_hours(project_dir):
    view = metric_view(project_dir, "store_ops_safety_metrics")
    measures = {m["name"]: " ".join(str(m["expr"]).split()) for m in view["measures"]}
    assert measures["incident_rate"] == (
        "200000 * MEASURE(store_incidents) / NULLIF(MEASURE(hours_worked_total), 0)"
    )
    assert (
        "COALESCE(SUM(incidents) FILTER (WHERE location_type = 'STORE'), 0)"
        in (measures["store_incidents"])
    )
    sql = (project_dir / "src/tables/gold/fct_store_ops_safety_month.sql").read_text("utf-8")
    assert "sp.location_type = 'STORE' AND h.location_id = sp.location_id" in sql  # DC rows: 0 h


def test_cash_measures_and_cashier_fact(project_dir):
    view = metric_view(project_dir, "store_ops_cash_metrics")
    measures = {m["name"]: " ".join(str(m["expr"]).split()) for m in view["measures"]}
    assert measures["short_void_correlation"] == "CORR(short_counts, voids)"
    assert measures["repeat_short_cashiers"] == "COALESCE(SUM(repeat_short_cashier), 0)"
    sql = (project_dir / "src/tables/gold/fct_store_ops_cash_cashier_month.sql").read_text("utf-8")
    assert "WHEN ABS(difference) < 1 THEN 1" in sql  # balanced = within one dollar
    assert "WHEN difference <= -1 THEN 1" in sql  # short
    assert "FULL OUTER JOIN void_agg" in sql  # a void without a count still has a row
    assert "fct_sales_void_cashier_day" in sql
    # no measure shares its name with a gold column that another measure sums
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    for view_name, fact in VIEWS.items():
        columns = set(
            re.findall(
                r"AS (\w+)\b",
                (
                    registry.base_dir / next(t.sql for t in registry.tables if t.name == fact)
                ).read_text("utf-8"),
            )
        )
        spec = metric_view(project_dir, view_name)
        summed = set(re.findall(r"SUM\((\w+)\)", yaml.dump(spec["measures"])))
        for m in spec["measures"]:
            if m["name"] in columns and m["name"] in summed - {m["name"]}:
                raise AssertionError((view_name, m["name"]))
