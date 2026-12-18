"""Business rules of the core project (platform rules: shared/tests/test_projects.py)."""

import importlib.util

from platform_common.tables import load_registry

DIMENSIONS = {
    "dim_store": {
        "store_id",
        "store_name",
        "region",
        "city",
        "selling_area_m2",
        "open_date",
        "dc_id",
        "is_virtual",
        "store_type",
    },
    "dim_product": {
        "product_id",
        "product_name",
        "category",
        "unit_price",
        "unit_cost",
        "subcategory",
        "brand_id",
        "case_size",
        "is_own_brand",
    },
    "dim_date": {
        "date",
        "month",
        "year",
        "quarter",
        "iso_week",
        "day_of_week",
        "ly_date",
        "month_ly",
        "fiscal_year",
        "fiscal_week",
        "fiscal_week_year",
        "period_454",
        "quarter_454",
        "week_of_period_454",
        "comparable_date_ly",
        "holiday_name",
        "holiday_names",
        "is_holiday",
        "is_store_closed",
        "is_reduced_hours",
        "is_ramadan",
        "is_lebaran",
        "is_cuti_bersama",
        "lebaran_day_offset",
        "lebaran_aligned_date_ly",
        "is_thr_window",
        "is_payday_window",
        "is_harbolnas",
        "harbolnas_event",
        "is_school_holiday",
        "season",
    },
    "dim_dc": {"dc_id", "dc_name", "city", "regions", "capacity_units_day"},
    "dim_supplier": {"supplier_id", "supplier_name", "lead_time_days"},
    "dim_brand": {"brand_id", "brand_name", "supplier_id", "supplier_name", "is_own_brand"},
    "dim_transporter": {"transporter_id", "transporter_name", "cities"},
}
STATIC = {"dim_date", "dim_dc", "dim_supplier", "dim_brand", "dim_transporter"}  # no SCD2
SCD2 = {"valid_from", "valid_to", "is_current"}


def _entrypoint(project_dir):
    spec = importlib.util.spec_from_file_location(
        "core_entrypoint", project_dir / "src" / "jobs" / "entrypoint.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_gold_holds_exactly_the_contracted_dimensions(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    gold = {t.name: t for t in registry.tables if t.layer == "gold"}
    assert set(gold) == set(DIMENSIONS)
    for name, columns in DIMENSIONS.items():
        sql = (registry.base_dir / gold[name].sql).read_text(encoding="utf-8")
        expected = columns | (SCD2 if name not in STATIC else set())
        missing = [c for c in expected if c not in sql]
        assert not missing, (name, missing)


def test_abac_tags_on_region_and_cost(project_dir):
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    tags = {t.name: t.column_tags for t in registry.tables if t.layer == "gold"}
    assert tags["dim_store"]["region"] == {"row_scope": "store_region"}
    assert tags["dim_product"]["unit_cost"] == {"sensitivity": "confidential"}


def test_quality_checks_cover_every_scd2_dimension(project_dir):
    checks = _entrypoint(project_dir).build_checks("prod", "gold")
    names = {c.name for c in checks}
    assert len(names) == len(checks)
    for table in ("dim_store", "dim_product"):
        assert f"{table}_one_current_row_per_key" in names
    assert "dim_date_covers_2024_to_2027" in names
    assert {
        "fiscal_calendar_covers_2025_to_2027_once",
        "dim_date_fiscal_columns_equal_source",
        "every_holiday_date_is_in_dim_date",
        "lebaran_aligned_date_has_same_offset",
    } <= {c.name for c in checks}
    assert all("`prod`.`gold`." in c.sql or "`prod`.`silver`." in c.sql for c in checks)


def test_bronze_reads_mdm_and_nothing_is_left_to_retire(project_dir):
    import yaml

    sources = yaml.safe_load((project_dir / "src/ingestion/sources.yml").read_text("utf-8"))
    assert sources["source"]["schema"] == "mdm"
    assert {t["target"]: t["load"] for t in sources["tables"]} == {
        "core_mdm_stores": "update",
        "core_mdm_products": "update",
        "core_mdm_distribution_centers": "update",
        "core_mdm_suppliers": "update",
        "core_mdm_brands": "update",
        "core_mdm_transporters": "update",
        "core_mdm_holidays": "overwrite",
        "core_mdm_fiscal_calendar": "overwrite",
    }
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    assert registry.retire == ()


def _quoted(text):
    import re

    return set(re.findall(r"'([A-Z_]+)'", text))


def test_silver_calendar_drop_rules_equal_the_bronze_quality_lists(project_dir):
    """A holiday type missing from a drop rule would quarantine real holidays."""
    import yaml

    tables = yaml.safe_load((project_dir / "src/tables/tables.yml").read_text("utf-8"))["tables"]
    dq = yaml.safe_load((project_dir / "src/quality/dq_checks.yml").read_text("utf-8"))["tables"]
    silver = next(t for t in tables if t["name"] == "core_holidays")
    kept = _quoted(silver["expect_or_drop"]["known_holiday_type"])
    accepted = {
        v.strip("'")
        for t in dq
        if t["table"] == "core_mdm_holidays"
        for c in t["checks"]
        if c["name"] == "valid_holiday_type"
        for v in c["check"]["arguments"]["allowed"]
    }
    assert kept == accepted == {"RELIGIOUS", "NATIONAL", "SHOPPING_EVENT", "SCHOOL"}
    fiscal = next(t for t in tables if t["name"] == "core_fiscal_calendar")
    bronze = {
        c["name"]: c["check"]["arguments"]["expression"]
        for t in dq
        if t["table"] == "core_mdm_fiscal_calendar"
        for c in t["checks"]
        if "expression" in c["check"]["arguments"]
    }
    for rule in ("valid_fiscal_week", "valid_year_weeks", "valid_period"):
        assert fiscal["expect_or_drop"][rule] == bronze[rule], rule


def test_dim_date_reads_only_the_source_calendars(project_dir):
    """No hard-coded holiday dates: the only literals are the Idul Fitri / Ramadan / event codes."""
    import re

    sql = (project_dir / "src/tables/gold/dim_date.sql").read_text("utf-8")
    assert "core_holidays" in sql and "core_fiscal_calendar" in sql
    dates = re.findall(r"DATE'(\d{4}-\d{2}-\d{2})'", sql)
    assert dates == ["2024-01-01", "2027-12-31"]


def test_own_brand_comes_from_the_brand_table(project_dir):
    brand = (project_dir / "src/tables/silver/core_brands.sql").read_text("utf-8")
    product = (project_dir / "src/tables/gold/dim_product.sql").read_text("utf-8")
    assert "is_own_brand" in brand and "core_brands" in product
