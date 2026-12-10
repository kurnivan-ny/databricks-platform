import textwrap

import pytest
from fakes import FakeSpark
from platform_common import job_entrypoint
from platform_common.metric_views import load_retired
from platform_common.retire import Retired, drop_retired, drop_sql, parse_retired, validate_retired
from platform_common.tables import build_tables, parse_registry, validate_registry

VALUES = {"catalog": "dev", "silver_schema": "silver", "gold_schema": "gold"}
SETTINGS = {"catalog": "catalog", "schemas": {"silver": "silver_schema", "gold": "gold_schema"}}


def test_drop_statements_resolve_the_schema_of_the_environment():
    assert (
        drop_sql(Retired("gold", "old_daily", "table"), "dev", {"gold_schema": "gold"})
        == "DROP TABLE IF EXISTS `dev`.`gold`.`old_daily`"
    )
    assert (
        drop_sql(Retired("semantic", "v", "view"), "prod", {"semantic_schema": "sem"})
        == "DROP VIEW IF EXISTS `prod`.`sem`.`v`"
    )
    with pytest.raises(KeyError):
        drop_sql(Retired("gold", "x"), "dev", {})


def test_validation_reports_bad_entries():
    retired = parse_retired(
        [
            {"schema": "gold", "name": "a b", "type": "table"},
            {"schema": "nope", "name": "x"},
            {"schema": "gold", "name": "kept"},
            {"schema": "gold", "name": "y", "type": "index"},
            {"schema": "gold", "name": "y"},
        ]
    )
    problems = "\n".join(validate_retired(retired, ["gold"], built=[("gold", "kept")]))
    for fragment in ("Invalid identifier", "schema must be one of", "still built", "type must be"):
        assert fragment in problems
    assert "listed twice" in problems
    with pytest.raises(ValueError, match="unknown keys"):
        parse_retired([{"schema": "gold", "name": "x", "oops": 1}])


def test_drop_retired_logs_and_runs_if_exists():
    spark, log = FakeSpark(), []
    run = drop_retired(spark, [Retired("gold", "old")], "dev", {"gold_schema": "gold"}, log.append)
    assert run == spark.statements == ["DROP TABLE IF EXISTS `dev`.`gold`.`old`"]
    assert log == ["retired table `dev`.`gold`.`old`"]


def _registry(retire):
    entry = {"name": "daily", "layer": "gold", "sql": "daily.sql", "write": "replace"}
    return parse_registry({"settings": SETTINGS, "tables": [entry], "retire": retire}, ".")


def test_tables_yml_retire_is_validated_against_built_tables():
    ok = _registry([{"schema": "gold", "name": "old_daily"}])
    assert all("retire" not in p for p in validate_registry(ok))
    clash = _registry([{"schema": "gold", "name": "daily"}])
    assert any("still built" in p for p in validate_registry(clash))


def test_build_tables_drops_retired_objects_of_the_built_layers_last(tmp_path):
    (tmp_path / "daily.sql").write_text("SELECT 1 AS x")
    (tmp_path / "tables.yml").write_text(
        textwrap.dedent(
            """
            settings:
              catalog: catalog
              schemas: {silver: silver_schema, gold: gold_schema}
            tables:
              - {name: daily, layer: gold, sql: daily.sql, write: replace}
            retire:
              - {schema: gold, name: old_daily}
              - {schema: silver, name: old_lines}
            """
        )
    )
    spark = FakeSpark()
    build_tables(spark, tmp_path / "tables.yml", VALUES, layers=["gold"], log=lambda m: None)
    assert spark.statements[-1] == "DROP TABLE IF EXISTS `dev`.`gold`.`old_daily`"
    assert not any("old_lines" in s for s in spark.statements), "silver was not built"


def test_metric_view_retire_file(tmp_path):
    assert load_retired(tmp_path) == ()
    (tmp_path / "retire.yml").write_text(
        textwrap.dedent(
            """
            retire:
              - {schema: gold, name: sales_store_metrics, type: view}
            """
        )
    )
    assert load_retired(tmp_path, ["sales_store_metrics"]) == (
        Retired("gold", "sales_store_metrics", "view"),
    )
    (tmp_path / "retire.yml").write_text(
        "retire:\n  - {schema: semantic, name: a, type: view}\n  - {schema: gold, name: b}\n"
    )
    with pytest.raises(ValueError, match=r"still built|only views"):
        load_retired(tmp_path, ["a"])


def test_publish_goes_to_the_semantic_schema_then_drops_retired_views(tmp_path):
    views = tmp_path / "src" / "metric_views"
    views.mkdir(parents=True)
    (views / "m.yaml").write_text(
        "version: 1.1\nsource: ${catalog}.${gold_schema}.t\n"
        "measures:\n  - name: n\n    expr: COUNT(1)\n"
    )
    (views / "retire.yml").write_text("retire:\n  - {schema: gold, name: m, type: view}\n")
    args = job_entrypoint.parse_args("sales", ["publish-metric-views", "--catalog=dev"])
    spark = FakeSpark()
    job_entrypoint.cmd_publish_metric_views(args, tmp_path, spark=spark)
    assert spark.statements[0] == "CREATE SCHEMA IF NOT EXISTS `dev`.`semantic`"
    assert spark.statements[1].startswith("CREATE OR REPLACE VIEW `dev`.`semantic`.`m`")
    assert "dev.gold.t" in spark.statements[1]
    assert spark.statements[-1] == "DROP VIEW IF EXISTS `dev`.`gold`.`m`"
    status = [s for s in spark.statements if "`dev`.`semantic`.`data_status`" in s]
    assert status and status[0].startswith("CREATE OR REPLACE VIEW"), "status view made too"
