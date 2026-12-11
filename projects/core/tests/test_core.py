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
    },
    "dim_date": {"date", "month", "year", "quarter", "iso_week", "day_of_week", "ly_date"},
    "dim_dc": {"dc_id", "dc_name", "city", "regions", "capacity_units_day"},
    "dim_supplier": {"supplier_id", "supplier_name", "lead_time_days"},
    "dim_brand": {"brand_id", "brand_name", "supplier_id", "supplier_name"},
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
    assert tags["dim_store"]["region"] == {"row_scope": "region"}
    assert tags["dim_product"]["unit_cost"] == {"sensitivity": "confidential"}


def test_quality_checks_cover_every_scd2_dimension(project_dir):
    checks = _entrypoint(project_dir).build_checks("prod", "gold")
    names = {c.name for c in checks}
    assert len(names) == len(checks)
    for table in ("dim_store", "dim_product"):
        assert f"{table}_one_current_row_per_key" in names
    assert "dim_date_covers_2024_to_2027" in names
    assert all("`prod`.`gold`." in c.sql for c in checks)


def test_bronze_reads_mdm_and_old_pos_tables_are_retired(project_dir):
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
    }
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    assert {r.name for r in registry.retire} == {"core_pos_stores", "core_pos_products"}
