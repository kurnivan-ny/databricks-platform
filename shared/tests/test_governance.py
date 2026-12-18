import pytest
from platform_common import governance
from platform_common.governance import Settings, UntaggedColumns, apply

SETTINGS = Settings(catalog="prod")


class Spark:
    """Records SQL; answers the tag audit and current_user()."""

    def __init__(self, untagged=()):
        self.statements, self.untagged = [], list(untagged)

    def sql(self, statement):
        self.statements.append(statement)
        rows = []
        if statement.startswith("SELECT c.table_schema"):
            rows = self.untagged
        elif statement == "SELECT current_user()":
            rows = [("deployer@example.com",)]
        elif statement.startswith("SHOW POLICIES"):
            rows = [("filter_by_region", "ROW_FILTER"), ("someone_elses", "ROW_FILTER")]
        return type("R", (), {"collect": lambda self: rows})()


def test_enforce_runs_audit_then_table_functions_policies_and_grants_last():
    spark = Spark()
    run = apply(spark, SETTINGS, enforce=True, log=lambda m: None)
    assert run[0].startswith("CREATE TABLE IF NOT EXISTS `prod`.`governance`.`user_access`")
    grants = governance.grant_sql(SETTINGS)
    assert run[-len(grants) :] == grants
    assert grants == [
        "GRANT USE CATALOG ON CATALOG `prod` TO `account users`",
        "GRANT USE SCHEMA, SELECT ON SCHEMA `prod`.`semantic` TO `account users`",
        "REVOKE ALL PRIVILEGES ON SCHEMA `prod`.`gold` FROM `account users`",
    ]
    assert "CREATE SCHEMA IF NOT EXISTS `prod`.`semantic`" in run
    assert run.index("CREATE SCHEMA IF NOT EXISTS `prod`.`semantic`") < run.index(grants[0])
    first_grant = next(i for i, s in enumerate(run) if s.startswith(("GRANT", "REVOKE")))
    last_policy = max(i for i, s in enumerate(run) if "POLICY" in s)
    assert last_policy < first_grant, "grants must come after the policies"
    assert spark.statements[0].startswith("SELECT c.table_schema"), "audit runs first"


def test_policies_exempt_the_deployer_and_match_the_governed_tags():
    mask, row_filter, store_filter = governance.policy_sql(SETTINGS, "deployer@example.com")
    for policy in (mask, row_filter, store_filter):
        assert "ON CATALOG `prod`" in policy
        assert "TO `account users` EXCEPT `deployer@example.com`" in policy
    assert "has_tag_value('sensitivity', 'confidential') AS c ON COLUMN c" in mask
    assert "COLUMN MASK `prod`.`governance`.`cost_mask`" in mask
    assert "has_tag_value('row_scope', 'region') AS r USING COLUMNS (r)" in row_filter
    # store-level tables (region + store_id) get their own policy; the region policy must
    # not match them (one row filter per table)
    assert "has_tag_value('row_scope', 'store_region') AS r" in store_filter
    assert "has_tag_value('row_scope', 'store') AS s USING COLUMNS (r, s)" in store_filter
    assert "ROW FILTER `prod`.`governance`.`store_filter`" in store_filter
    assert "store" not in row_filter.split("MATCH COLUMNS")[1]
    with pytest.raises(ValueError):
        governance.policy_sql(SETTINGS, "x`; DROP")


def test_functions_deny_by_default_and_avoid_the_shadowed_region_column():
    row_filter, store_filter, mask = governance.function_sql(SETTINGS)
    assert "(row_region STRING)" in row_filter
    assert "a.region = '*' OR a.region = row_region" in row_filter
    # a store manager's row (store_id set) grants no region-wide rows
    assert "(a.store_id IS NULL OR a.store_id = '*')" in row_filter
    assert "(row_region STRING, row_store_id STRING)" in store_filter
    assert "a.region = '*'" in store_filter
    assert "a.store_id = row_store_id" in store_filter
    assert "lower(a.user_email) = lower(current_user())" in store_filter
    assert "RETURN EXISTS" in store_filter
    assert "lower(a.user_email) = lower(current_user())" in row_filter
    assert "RETURN EXISTS" in row_filter  # missing user -> false -> no rows
    assert "THEN value END" in mask  # no ELSE -> NULL unless can_see_cost


def test_store_column_is_added_to_an_existing_access_table_once():
    class Described(Spark):
        def __init__(self, columns):
            super().__init__()
            self.columns = columns

        def sql(self, statement):
            if statement.startswith("DESCRIBE TABLE"):
                self.statements.append(statement)
                rows = [(c,) for c in self.columns]
                return type("R", (), {"collect": lambda self: rows})()
            return super().sql(statement)

    old = Described(["user_email", "region", "can_see_cost", "note", "granted_at"])
    assert governance.store_column_sql(SETTINGS) in apply(
        old, SETTINGS, enforce=True, log=lambda m: None
    )
    new = Described(["user_email", "region", "can_see_cost", "note", "granted_at", "store_id"])
    assert governance.store_column_sql(SETTINGS) not in apply(
        new, SETTINGS, enforce=True, log=lambda m: None
    )
    assert "store_id STRING" in governance.access_table_sql(SETTINGS)


def test_audit_accepts_both_region_tag_values_and_requires_the_store_tag():
    sql = governance.untagged_columns_sql(SETTINGS)
    assert "lower(c.column_name) LIKE 'store_id'" in sql
    assert (
        "(g.tag_name = 'row_scope' AND g.tag_value = 'region') OR (g.tag_name = 'row_scope'" in sql
    )
    assert "g.tag_value = 'store_region'" in sql


def test_untagged_columns_block_everything():
    spark = Spark(untagged=[("gold", "new_table", "cogs", "sensitivity=confidential")])
    with pytest.raises(UntaggedColumns, match=r"gold.new_table.cogs"):
        apply(spark, SETTINGS, enforce=True, log=lambda m: None)
    assert spark.statements == [spark.statements[0]], "nothing after the audit"


def test_audit_covers_cost_and_region_columns_of_tables_only():
    sql = governance.untagged_columns_sql(SETTINGS)
    assert "lower(c.column_name) LIKE 'cogs%'" in sql
    assert "lower(c.column_name) LIKE 'region'" in sql
    assert "t.table_type IN ('MANAGED', 'EXTERNAL')" in sql
    assert "c.table_schema IN ('semantic', 'gold')" in sql


def test_not_enforced_only_drops_policies():
    spark = Spark()
    run = apply(spark, Settings(catalog="dev"), enforce=False, log=lambda m: None)
    assert run[0].startswith("CREATE TABLE IF NOT EXISTS `dev`.`governance`.`user_access`")
    assert run[1:] == ["DROP POLICY filter_by_region ON CATALOG `dev`"]
    assert not [s for s in run if "GRANT" in s or "FUNCTION" in s]


def test_settings_reject_bad_identifiers():
    with pytest.raises(ValueError):
        Settings(catalog="prod; DROP")
    with pytest.raises(ValueError):
        Settings(catalog="prod", viewer_schemas=("gold", "x-y"))


def test_a_schema_cannot_be_granted_and_revoked():
    from platform_common.governance import Settings

    with pytest.raises(ValueError, match="both granted and revoked"):
        Settings(catalog="prod", viewer_schemas=("gold", "semantic"))
