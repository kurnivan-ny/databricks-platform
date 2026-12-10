"""Static checks of the governance bundle and the tags it relies on (no workspace needed)."""

import importlib.util
from pathlib import Path

import pytest
import yaml
from platform_common.governance import REQUIRED_TAGS
from platform_common.tables import load_registry

PROJECT = Path(__file__).resolve().parents[1]
REPO = PROJECT.parents[1]


@pytest.fixture(scope="module")
def bundle():
    return yaml.safe_load((PROJECT / "databricks.yml").read_text(encoding="utf-8"))


def test_abac_is_enforced_in_prod_only(bundle):
    assert bundle["targets"]["prod"]["variables"]["enforce_abac"] == "true"
    assert bundle["targets"]["dev"]["variables"]["enforce_abac"] == "false"
    assert bundle["variables"]["enforce_abac"]["default"] == "false"
    assert bundle["targets"]["prod"]["mode"] == "production"
    assert bundle["targets"]["prod"]["run_as"]["user_name"] == "${workspace.current_user.userName}"


def test_job_passes_the_target_settings():
    job = yaml.safe_load((PROJECT / "resources" / "job.yml").read_text(encoding="utf-8"))
    task = job["resources"]["jobs"]["governance_daily"]["tasks"][0]
    params = task["spark_python_task"]["parameters"]
    assert "--enforce=${var.enforce_abac}" in params
    assert "--catalog=${var.catalog}" in params


def test_every_gold_cost_and_region_column_of_sales_is_tagged():
    """The job refuses to grant if a tag is missing; catch it before deploying."""
    registry = load_registry(REPO / "projects" / "sales" / "src" / "tables" / "tables.yml")
    gold = [t for t in registry.tables if t.layer == "gold"]
    assert gold
    for table in gold:
        sql = (registry.base_dir / table.sql).read_text(encoding="utf-8").lower()
        for (key, value), patterns in REQUIRED_TAGS.items():
            for pattern in patterns:
                column = pattern.rstrip("%")
                names = [column, f"{column}_py"] if pattern.endswith("%") else [column]
                for name in names:
                    if f"as {name}" in sql or f" {name}," in sql or f".{name}," in sql:
                        assert table.column_tags.get(name, {}).get(key) == value, (
                            table.name,
                            name,
                        )


def test_entrypoint_runs_apply_with_parsed_settings():
    path = PROJECT / "src" / "jobs" / "entrypoint.py"
    spec = importlib.util.spec_from_file_location("governance_entrypoint", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    class Spark:
        def sql(self, statement):
            rows = [("mask_confidential",)] if statement.startswith("SHOW POLICIES") else []
            return type("R", (), {"collect": lambda self: rows})()

    run = module.main(["--catalog=dev", "--enforce=false"], spark=Spark())
    assert run[-1] == "DROP POLICY mask_confidential ON CATALOG `dev`"
    with pytest.raises(SystemExit):
        module.parse_args(["--catalog=dev", "--enforce=maybe"])


def _verify_module():
    path = PROJECT / "verify.py"
    spec = importlib.util.spec_from_file_location("governance_verify", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_verify_checks_policies_tags_and_access_table_when_enforced():
    from platform_common.governance import Settings

    verify = _verify_module()

    def query(sql):
        if sql.startswith("SHOW POLICIES"):
            return [["mask_confidential"], ["filter_by_region"]]
        if sql.startswith("SHOW GRANTS ON SCHEMA `prod`.`semantic`"):
            return [["account users", "USE SCHEMA", "SCHEMA", "prod.semantic"]]
        if sql.startswith("SELECT c.table_schema"):
            return [["gold", "new", "cogs", "sensitivity=confidential"]]
        return [["2"]]

    results = verify.checks(Settings(catalog="prod"), True, query)
    assert [ok for ok, _ in results] == [True, False, True, False, True]
    assert "missing SELECT" in results[1][1]
    assert "no access to `prod`.`gold`" in results[2][1]
    assert "gold.new.cogs" in results[3][1]


def test_verify_passes_when_account_users_read_the_semantic_schema():
    from platform_common.governance import Settings

    verify = _verify_module()

    def query(sql):
        if sql.startswith("SHOW POLICIES"):
            return [["mask_confidential"], ["filter_by_region"]]
        if sql.startswith("SHOW GRANTS ON SCHEMA `prod`.`semantic`"):
            return [
                ["account users", "USE SCHEMA", "SCHEMA", "prod.semantic"],
                ["account users", "SELECT", "SCHEMA", "prod.semantic"],
            ]
        if sql.startswith("SHOW GRANTS ON SCHEMA `prod`.`gold`"):
            return [["data engineers", "SELECT", "SCHEMA", "prod.gold"]]
        if sql.startswith("SELECT c.table_schema"):
            return []
        return [["2"]]

    assert all(ok for ok, _ in verify.checks(Settings(catalog="prod"), True, query))


def test_verify_fails_while_account_users_still_read_gold():
    from platform_common.governance import Settings

    verify = _verify_module()

    def query(sql):
        if sql.startswith("SHOW POLICIES"):
            return [["mask_confidential"], ["filter_by_region"]]
        if sql.startswith("SHOW GRANTS"):
            return [
                ["account users", "USE SCHEMA", "SCHEMA", "x"],
                ["account users", "SELECT", "SCHEMA", "x"],
            ]
        if sql.startswith("SELECT c.table_schema"):
            return []
        return [["2"]]

    results = verify.checks(Settings(catalog="prod"), True, query)
    assert [ok for ok, _ in results] == [True, True, False, True, True]


def test_verify_expects_no_policies_when_not_enforced():
    from platform_common.governance import Settings

    verify = _verify_module()
    clean = verify.checks(Settings(catalog="dev"), False, lambda sql: [["someone_elses"]])
    assert clean[0][0] is True
    left = verify.checks(Settings(catalog="dev"), False, lambda sql: [["filter_by_region"]])
    assert left[0][0] is False
