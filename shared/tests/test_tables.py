import textwrap

import pytest
from fakes import FakeSpark
from platform_common.tables import (
    ExpectationFailed,
    PriorYear,
    build_table,
    build_tables,
    load_registry,
    merge_sql,
    parse_registry,
    prior_year_sql,
    scd2_merge_sql,
    scd2_stage_sql,
    validate_registry,
)

VALUES = {
    "catalog": "dev",
    "bronze_schema": "bronze",
    "silver_schema": "silver",
    "gold_schema": "gold",
}
SETTINGS = {
    "catalog": "catalog",
    "schemas": {"bronze": "bronze_schema", "silver": "silver_schema", "gold": "gold_schema"},
}


@pytest.fixture
def registry_dir(tmp_path):
    (tmp_path / "silver").mkdir()
    (tmp_path / "gold").mkdir()
    (tmp_path / "silver" / "lines.sql").write_text(
        "SELECT * FROM ${catalog}.${bronze_schema}.raw\n"
    )
    (tmp_path / "gold" / "daily.sql").write_text(
        "SELECT store_id, SUM(x) AS x FROM ${catalog}.${silver_schema}.lines GROUP BY store_id;\n"
    )
    (tmp_path / "tables.yml").write_text(
        textwrap.dedent(
            """
            settings:
              catalog: catalog
              schemas: {bronze: bronze_schema, silver: silver_schema, gold: gold_schema}
            tables:
              - name: lines
                layer: silver
                sql: silver/lines.sql
                write: merge
                keys: [txn_id, line_no]
                expect_or_drop: {positive_quantity: "quantity > 0"}
              - name: daily
                layer: gold
                sql: gold/daily.sql
                write: replace
                comment: Daily totals.
                column_tags: {store_id: {row_scope: region}}
            """
        )
    )
    return tmp_path


def spec_named(registry, name):
    return next(t for t in registry.tables if t.name == name)


def test_registry_loads_and_validates(registry_dir):
    registry = load_registry(registry_dir / "tables.yml")
    assert validate_registry(registry) == []
    assert [t.name for t in registry.tables] == ["lines", "daily"]
    assert spec_named(registry, "lines").keys == ("txn_id", "line_no")


@pytest.mark.parametrize(
    ("entry", "fragment"),
    [
        ({"name": "t", "layer": "platinum", "write": "replace", "sql": "x.sql"}, "unknown layer"),
        ({"name": "t", "layer": "gold", "write": "upsert", "sql": "x.sql"}, "unknown write mode"),
        ({"name": "t", "layer": "gold", "write": "replace"}, "'sql' is required"),
        ({"name": "t", "layer": "gold", "write": "merge", "sql": "x.sql"}, "merge needs 'keys'"),
        ({"name": "t", "layer": "gold", "write": "replace", "sql": "missing.sql"}, "not found"),
        (
            {"name": "t", "layer": "gold", "write": "append_new_files", "sql": "x.sql"},
            "unknown write mode",
        ),
        (
            {"name": "t-1", "layer": "gold", "write": "replace", "sql": "x.sql"},
            "Invalid identifier",
        ),
        (
            {
                "name": "t",
                "layer": "gold",
                "write": "replace",
                "sql": "x.sql",
                "column_tags": {"c": {"k": "it's"}},
            },
            "invalid tag",
        ),
        (
            {
                "name": "t",
                "layer": "gold",
                "write": "replace",
                "sql": "x.sql",
                "column_tags": {"c": {}},
            },
            "has no tags",
        ),
        (
            {"name": "t", "layer": "gold", "write": "replace", "sql": "x.sql", "comment": "it's"},
            "quotes",
        ),
    ],
)
def test_invalid_entries_are_reported(tmp_path, entry, fragment):
    (tmp_path / "x.sql").write_text("SELECT 1")
    registry = parse_registry({"settings": SETTINGS, "tables": [entry]}, tmp_path)
    assert any(fragment in p for p in validate_registry(registry)), validate_registry(registry)


def test_unknown_keys_and_placeholders_are_rejected(tmp_path):
    with pytest.raises(ValueError, match="unknown keys"):
        parse_registry({"tables": [{"name": "t", "colour": "red"}]}, tmp_path)
    (tmp_path / "x.sql").write_text("SELECT * FROM ${nope}.t; SELECT 2")
    registry = parse_registry(
        {
            "settings": SETTINGS,
            "tables": [{"name": "t", "layer": "gold", "write": "replace", "sql": "x.sql"}],
        },
        tmp_path,
    )
    problems = " | ".join(validate_registry(registry))
    assert "unknown placeholders ['nope']" in problems
    assert "single SELECT" in problems


def test_replace_creates_table_from_rendered_sql(registry_dir):
    registry = load_registry(registry_dir / "tables.yml")
    spark = FakeSpark()
    result = build_table(spark, registry, spec_named(registry, "daily"), VALUES, log=lambda m: None)
    stage = spark.executed("CREATE OR REPLACE TEMP VIEW _stage_daily AS")[0]
    assert "FROM dev.silver.lines GROUP BY store_id" in stage and not stage.endswith(";")
    assert spark.executed(
        "CREATE OR REPLACE TABLE `dev`.`gold`.`daily` AS SELECT * FROM _stage_daily"
    )
    assert spark.executed("COMMENT ON TABLE `dev`.`gold`.`daily` IS 'Daily totals.'")
    assert spark.executed(
        "ALTER TABLE `dev`.`gold`.`daily` ALTER COLUMN `store_id` SET TAGS ('row_scope' = 'region')"
    )
    assert result.rows_written == 10


def test_merge_into_existing_table_with_quarantine(registry_dir):
    registry = load_registry(registry_dir / "tables.yml")
    spark = FakeSpark(existing={"dev.silver.lines"}, counts={"ops`.`quarantine` WHERE": 2})
    result = build_table(
        spark, registry, spec_named(registry, "lines"), VALUES, log=lambda m: None, project="shop"
    )
    quarantine = "`dev`.`ops`.`quarantine`"
    assert spark.executed(f"CREATE TABLE IF NOT EXISTS {quarantine}")
    assert spark.executed(f"ALTER TABLE {quarantine} SET TAGS ('sensitivity' = 'confidential')")
    assert spark.executed(f"DELETE FROM {quarantine} WHERE table_name = 'dev.silver.lines'")
    (insert,) = spark.executed(f"INSERT INTO {quarantine}")
    assert "'shop', 'dev.silver.lines'" in insert and "to_json(struct(*))" in insert
    assert "'positive_quantity'" in insert
    assert not spark.executed("CREATE OR REPLACE TABLE `dev`.`silver`.`lines_quarantine`")
    (merge,) = spark.executed("MERGE WITH SCHEMA EVOLUTION INTO")
    assert "USING _stage_lines_valid AS s" in merge
    assert "t.`txn_id` <=> s.`txn_id` AND t.`line_no` <=> s.`line_no`" in merge
    assert merge.endswith("WHEN NOT MATCHED BY SOURCE THEN DELETE")
    assert result.quarantined == 2


def test_merge_creates_table_on_first_run(registry_dir):
    registry = load_registry(registry_dir / "tables.yml")
    spark = FakeSpark()
    build_table(spark, registry, spec_named(registry, "lines"), VALUES, log=lambda m: None)
    assert not spark.executed("MERGE WITH SCHEMA EVOLUTION INTO")
    assert spark.executed(
        "CREATE OR REPLACE TABLE `dev`.`silver`.`lines` AS SELECT * FROM _stage_lines_valid"
    )


def test_expect_or_fail_aborts_before_writing(tmp_path):
    (tmp_path / "x.sql").write_text("SELECT 1 AS a")
    registry = parse_registry(
        {
            "settings": SETTINGS,
            "tables": [
                {
                    "name": "t",
                    "layer": "gold",
                    "write": "replace",
                    "sql": "x.sql",
                    "expect_or_fail": {"a_positive": "a > 0"},
                }
            ],
        },
        tmp_path,
    )
    spark = FakeSpark(counts={"WHERE NOT COALESCE((a > 0), FALSE)": 3})
    with pytest.raises(ExpectationFailed, match="3 row"):
        build_table(spark, registry, registry.tables[0], VALUES, log=lambda m: None)
    assert not spark.executed("CREATE OR REPLACE TABLE")


def test_build_tables_filters_layers_and_checks_values(registry_dir):
    spark = FakeSpark()
    results = build_tables(
        spark, registry_dir / "tables.yml", VALUES, layers=["gold"], log=lambda m: None
    )
    assert [r.table for r in results] == ["`dev`.`gold`.`daily`"]
    with pytest.raises(KeyError):
        build_tables(spark, registry_dir / "tables.yml", {"catalog": "dev"}, log=lambda m: None)
    with pytest.raises(ValueError, match="unknown layer"):
        build_tables(
            spark, registry_dir / "tables.yml", VALUES, layers=["platinum"], log=lambda m: None
        )


def test_merge_sql_without_delete():
    sql = merge_sql("`c`.`s`.`t`", "v", ["id"], delete_missing=False)
    assert "NOT MATCHED BY SOURCE" not in sql


def scd2_registry(tmp_path, **extra):
    (tmp_path / "p.sql").write_text("SELECT product_id, price, updated_at FROM x")
    entry = {"name": "products_history", "layer": "silver", "write": "scd2", "sql": "p.sql"}
    entry.update({"keys": ["product_id"], "effective_from": "updated_at", **extra})
    return parse_registry({"settings": SETTINGS, "tables": [entry]}, tmp_path)


def test_scd2_is_validated(tmp_path):
    assert validate_registry(scd2_registry(tmp_path)) == []
    assert any(
        "scd2 needs 'keys'" in p for p in validate_registry(scd2_registry(tmp_path, keys=[]))
    )
    registry = parse_registry(
        {
            "settings": SETTINGS,
            "tables": [
                {
                    "name": "t",
                    "layer": "gold",
                    "write": "replace",
                    "sql": "p.sql",
                    "effective_from": "updated_at",
                }
            ],
        },
        tmp_path,
    )
    assert any("only for write: scd2" in p for p in validate_registry(registry))


def test_scd2_versions_hash_only_tracked_columns():
    sql = scd2_stage_sql(
        "v", "src", ["product_id"], ["product_id", "price", "updated_at"], "updated_at"
    )
    assert "sha2(to_json(struct(`price`)), 256) AS row_hash" in sql
    assert "CAST(`updated_at` AS TIMESTAMP) AS valid_from" in sql
    assert "TRUE AS is_current" in sql
    assert "current_timestamp() AS valid_from" in scd2_stage_sql("v", "s", ["k"], ["k", "a"], None)


def test_scd2_merge_closes_changed_versions_and_inserts_new_ones():
    sql = scd2_merge_sql("`c`.`s`.`h`", "v", ["product_id"], ["product_id", "price"], True)
    assert "SELECT s.`product_id` AS `_mk_product_id`, s.* FROM v AS s" in sql
    assert "UNION ALL SELECT NULL AS `_mk_product_id`, s.* FROM v AS s" in sql
    assert "c.is_current WHERE c.row_hash <> s.row_hash" in sql
    assert "ON t.`product_id` <=> s.`_mk_product_id` AND t.is_current" in sql
    assert "THEN UPDATE SET is_current = FALSE, valid_to = s.valid_from" in sql
    assert (
        "INSERT (`product_id`, `price`, `valid_from`, `valid_to`, `is_current`, `row_hash`)" in sql
    )
    assert sql.endswith("THEN UPDATE SET is_current = FALSE, valid_to = current_timestamp()")
    kept = scd2_merge_sql("`c`.`s`.`h`", "v", ["product_id"], ["product_id"], False)
    assert "NOT MATCHED BY SOURCE" not in kept


def test_scd2_first_build_creates_then_merges(tmp_path):
    registry = scd2_registry(tmp_path)
    spec = registry.tables[0]
    columns = ["product_id", "price", "updated_at"]
    spark = FakeSpark(columns=columns)
    build_table(spark, registry, spec, VALUES, log=lambda m: None)
    assert spark.executed(
        "CREATE OR REPLACE TABLE `dev`.`silver`.`products_history` AS SELECT * FROM "
        "_stage_products_history_scd2"
    )
    spark = FakeSpark(existing={"dev.silver.products_history"}, columns=columns)
    build_table(spark, registry, spec, VALUES, log=lambda m: None)
    assert spark.executed("MERGE INTO `dev`.`silver`.`products_history` AS t USING (")


def test_scd2_adds_new_columns_to_an_existing_table_before_merging(tmp_path):
    registry = scd2_registry(tmp_path)

    class OldTarget(FakeSpark):
        def table(self, name: str):
            if name == "dev.silver.products_history":  # built before the select got `brand`
                return type("Frame", (), {"columns": ["product_id", "price"]})()
            return super().table(name)

    spark = OldTarget(
        existing={"dev.silver.products_history"}, columns=["product_id", "price", "brand"]
    )
    build_table(spark, registry, registry.tables[0], VALUES, log=lambda m: None)
    alter = spark.executed("ALTER TABLE `dev`.`silver`.`products_history` ADD COLUMNS")
    assert alter and "`brand` string" in alter[0] and "`price`" not in alter[0]
    assert spark.statements.index(alter[0]) < spark.statements.index(
        spark.executed("MERGE INTO")[0]
    )


# --------------------------------------------------------------------------- prior_year


def prior_year_registry(tmp_path, **prior):
    (tmp_path / "gold").mkdir(exist_ok=True)
    (tmp_path / "gold" / "day.sql").write_text(
        "SELECT store_id, business_date, SUM(x) AS net_sales\n"
        "FROM ${catalog}.${silver_schema}.lines GROUP BY ALL;\n"
    )
    entry = {
        "name": "fct_day",
        "layer": "gold",
        "sql": "gold/day.sql",
        "write": "replace",
        "prior_year": {"keys": ["store_id"], "date": "business_date", "columns": ["net_sales"]}
        | prior,
    }
    return parse_registry({"settings": SETTINGS, "tables": [entry]}, tmp_path)


def test_prior_year_wraps_the_select_with_a_self_join(tmp_path):
    registry = prior_year_registry(tmp_path)
    assert validate_registry(registry) == []
    spark = FakeSpark()
    build_table(spark, registry, registry.tables[0], VALUES, log=lambda m: None)
    (stage,) = spark.executed("CREATE OR REPLACE TEMP VIEW _stage_fct_day AS")
    assert stage == (
        "CREATE OR REPLACE TEMP VIEW _stage_fct_day AS WITH _cur AS (\n"
        "SELECT store_id, business_date, SUM(x) AS net_sales\n"
        "FROM dev.silver.lines GROUP BY ALL\n"
        ")\n"
        "SELECT c.*, p.`net_sales` AS `net_sales_py`\n"
        "FROM _cur AS c\n"
        "LEFT JOIN _cur AS p ON c.`store_id` <=> p.`store_id` "
        "AND p.`business_date` = add_months(c.`business_date`, -12)"
    )
    assert spark.executed("CREATE OR REPLACE TABLE `dev`.`gold`.`fct_day` AS SELECT * FROM")


def test_prior_year_offset_in_days_keeps_the_weekday():
    prior = PriorYear.parse({"keys": [], "date": "d", "offset": "364 days", "columns": ["a", "b"]})
    sql = prior_year_sql("SELECT 1", prior)
    assert "SELECT c.*, p.`a` AS `a_py`, p.`b` AS `b_py`" in sql
    assert sql.endswith("LEFT JOIN _cur AS p ON p.`d` = date_add(c.`d`, -364)")


@pytest.mark.parametrize(
    ("prior", "fragment"),
    [
        ({"offset": "1 year"}, "offset must look like"),
        ({"columns": []}, "'columns' is required"),
        ({"date": ""}, "'date' is required"),
        ({"keys": ["business_date"]}, "must not be a key"),
        ({"columns": ["bad col"]}, "prior_year column"),
    ],
)
def test_prior_year_problems_are_reported(tmp_path, prior, fragment):
    problems = " | ".join(validate_registry(prior_year_registry(tmp_path, **prior)))
    assert fragment in problems, problems


def test_prior_year_unknown_keys_are_rejected(tmp_path):
    with pytest.raises(ValueError, match="prior_year: unknown keys"):
        prior_year_registry(tmp_path, lag="1 year")


def test_silver_build_drops_the_legacy_quarantine_table_first(registry_dir):
    registry = load_registry(registry_dir / "tables.yml")
    spark = FakeSpark()
    build_table(spark, registry, spec_named(registry, "lines"), VALUES, log=lambda m: None)
    legacy = "DROP TABLE IF EXISTS `dev`.`silver`.`lines_quarantine`"
    assert legacy in spark.statements
    assert spark.statements.index(legacy) < spark.statements.index(
        next(s for s in spark.statements if s.startswith("DELETE FROM `dev`.`ops`.`quarantine`"))
    )
    gold = FakeSpark()
    build_table(gold, registry, spec_named(registry, "daily"), VALUES, log=lambda m: None)
    assert not any("quarantine" in s for s in gold.statements)
