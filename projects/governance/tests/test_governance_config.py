"""Static checks of the governance bundle and the tags it relies on (no workspace needed)."""

import importlib.util
import re
from pathlib import Path

import pytest
import yaml
from platform_common.governance import ALTERNATIVE_TAGS, REQUIRED_TAGS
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


def _like(pattern: str) -> re.Pattern:
    return re.compile(
        "^"
        + "".join(".*" if c == "%" else "." if c == "_" else re.escape(c) for c in pattern)
        + "$"
    )


def _output_columns(sql: str) -> set[str]:
    """Aliases (`AS name`) and bare select-list names of a gold SELECT, comments removed."""
    sql = re.sub(r"--[^\n]*", "", sql.lower())
    aliases = set(re.findall(r"\bas\s+`?(\w+)`?", sql))
    bare = set(re.findall(r"^\s*(?:\w+\.)?(\w+),?\s*$", sql, re.M))
    return aliases | bare


CHAIN_LEVEL = {"fct_merchandising_category_month"}


def test_every_gold_cost_and_region_column_is_tagged():
    """The job refuses to grant if a tag is missing; catch it before deploying."""
    checked = 0
    for path in sorted((REPO / "projects").glob("*/src/tables/tables.yml")):
        registry = load_registry(path)
        for table in (t for t in registry.tables if t.layer == "gold"):
            columns = _output_columns((registry.base_dir / table.sql).read_text("utf-8"))
            for (key, value), patterns in REQUIRED_TAGS.items():
                accepted = {value, *(v for (k, v) in ALTERNATIVE_TAGS.get((key, value), ()))}
                for name in sorted(columns):
                    if table.name in CHAIN_LEVEL and name == "store_id":
                        continue  # store_id only inside a CTE: the regex below sees it
                    if any(_like(p).match(name) for p in patterns):
                        checked += 1
                        assert table.column_tags.get(name, {}).get(key) in accepted, (
                            path.parent.parent.parent.name,
                            table.name,
                            name,
                        )
    assert checked > 30


def test_required_tag_patterns_cover_the_confidential_measures():
    patterns = REQUIRED_TAGS[("sensitivity", "confidential")]
    for name in (
        "cogs", "cogs_py", "gross_margin", "operating_profit_py", "opex", "opex_py", "rent",
        "rent_py", "staff_cost", "staff_cost_py", "utilities", "marketing", "stock_value_py",
        "funding_amount", "hourly_rate", "markdown_amount", "points_balance", "transport_cost",
        "manpower_cost", "labour_cost", "unit_cost",
    ):  # fmt: skip
        assert any(_like(p).match(name) for p in patterns), name
    for name in ("net_sales", "rental_type", "marketing_channel", "units", "region"):
        assert not any(_like(p).match(name) for p in patterns), name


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
            return [["mask_confidential"], ["filter_by_region"], ["filter_by_store"]]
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
            return [["mask_confidential"], ["filter_by_region"], ["filter_by_store"]]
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
            return [["mask_confidential"], ["filter_by_region"], ["filter_by_store"]]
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


def test_store_tags_come_in_pairs_and_match_a_real_store_column():
    """A table tags region=store_region together with store_id=store (and never one without the
    other), so exactly one row-filter policy matches each table."""
    stores = 0
    for path in sorted((REPO / "projects").glob("*/src/tables/tables.yml")):
        registry = load_registry(path)
        for table in (t for t in registry.tables if t.layer == "gold"):
            tags = table.column_tags
            region = tags.get("region", {}).get("row_scope")
            store = tags.get("store_id", {}).get("row_scope")
            assert (region == "store_region") == (store == "store"), table.name
            if store:
                stores += 1
                columns = _output_columns((registry.base_dir / table.sql).read_text("utf-8"))
                assert "store_id" in columns or "*" in (registry.base_dir / table.sql).read_text(
                    "utf-8"
                ), table.name
    assert stores >= 30


def test_verify_expects_no_policies_when_not_enforced():
    from platform_common.governance import Settings

    verify = _verify_module()
    clean = verify.checks(Settings(catalog="dev"), False, lambda sql: [["someone_elses"]])
    assert clean[0][0] is True
    left = verify.checks(Settings(catalog="dev"), False, lambda sql: [["filter_by_region"]])
    assert left[0][0] is False
