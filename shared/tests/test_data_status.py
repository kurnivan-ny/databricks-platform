import re

import pytest
from fakes import FakeSpark
from platform_common.dashboards import build, data_status_datasets
from platform_common.data_status import create_view, view_sql


def test_view_reads_gold_tables_ingestion_and_dq_per_project():
    sql = view_sql("prod")
    assert sql.startswith("CREATE OR REPLACE VIEW `prod`.`semantic`.`data_status`")
    assert "`prod`.information_schema.tables" in sql
    assert "table_schema = 'gold'" in sql
    assert "`prod`.`ops`.`ingestion_runs`" in sql and "`prod`.`ops`.`dq_results`" in sql
    for item in ("Last refresh (UTC)", "Refresh status", "Last ingestion", "Data quality"):
        assert item in sql


def test_merchandising_tables_are_found_by_the_project_name_rule():
    sql = view_sql("prod")
    assert "t.table_name RLIKE concat('^(fct_|agg_)?', p.project, '_')" in sql
    assert "TABLE_PREFIX" not in sql and "merch_" not in sql


def test_create_view_makes_the_ops_tables_first():
    spark = FakeSpark()
    create_view(spark, "dev", log=lambda m: None)
    assert spark.statements[0].startswith("CREATE SCHEMA IF NOT EXISTS `dev`.`ops`")
    assert any(
        s.startswith("CREATE OR REPLACE VIEW `dev`.`semantic`.`data_status`")
        for s in spark.statements
    )
    assert spark.statements[-1] == "DROP VIEW IF EXISTS `dev`.`ops`.`data_status`"
    assert any("`ingestion_runs`" in s for s in spark.statements[:-1])


def test_datasets_keep_their_names_and_columns_but_read_the_view():
    freshness, status = data_status_datasets("sales")
    assert (freshness["name"], status["name"]) == ("data_freshness", "data_status")
    for column in ("refreshed_at", "refreshed_label", "hours_since_refresh"):
        assert f"AS {column}" in freshness["sql"] or column in freshness["sql"].split("\n")[1]
    assert "SELECT sort_order, item, detail" in status["sql"]
    for dataset in (freshness, status):
        assert "FROM __CATALOG__.__SEMANTIC_SCHEMA__.data_status" in dataset["sql"]
        assert "project = 'sales'" in dataset["sql"]
    with pytest.raises(ValueError):
        data_status_datasets("sales'; DROP")


def test_specs_can_ask_for_the_datasets():
    spec = {"datasets": [{"data_status": "sales"}], "pages": []}
    names = [d["name"] for d in build(spec)["datasets"]]
    assert names == ["data_freshness", "data_status"]


def test_the_weekly_forecast_project_is_late_after_eight_days_and_finds_its_tables():
    sql = view_sql("prod")
    assert "CASE r.project WHEN 'forecasting' THEN 192 ELSE 26 END" in sql
    # fct_forecasting_* tables are found by the normal project-name rule
    assert "t.table_name RLIKE concat('^(fct_|agg_)?', p.project, '_')" in sql
    assert "TABLE_PREFIX" not in sql and "fct_forecast_" not in sql
    assert "CASE r.project WHEN 'forecasting' THEN '_weekly' ELSE '_daily' END" in sql


def test_store_ops_gold_tables_map_to_the_store_ops_project():
    """The refresh time of a project comes from tables named fct_/agg_<project>_*."""
    sql = view_sql("prod")
    assert "concat('^(fct_|agg_)?', p.project, '_')" in sql
    pattern = re.compile("^(fct_|agg_)?store_ops_")
    for table in (
        "fct_store_ops_shift_day",
        "fct_store_ops_labour_location_day",
        "fct_store_ops_headcount_month",
        "store_ops_shifts",
    ):
        assert pattern.match(table), table
    for table in ("fct_sales_store_day", "dim_store", "fct_finance_store_month"):
        assert not pattern.match(table), table
