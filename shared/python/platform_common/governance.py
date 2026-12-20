"""Attribute-based access control (ABAC) for a catalog, with a table of who may see what.

Attributes are Unity Catalog **governed tags** on columns (set by the table builder from
``column_tags`` in each project's ``tables.yml``):

    sensitivity = confidential   value masked (NULL) unless the user may see costs
    row_scope   = region         rows filtered to the regions the user may see
                                 (tables with a region but no store column)
    row_scope   = store_region   the region column of a table that also has store_id, and
    row_scope   = store          its store_id column: rows filtered to the user's regions or,
                                 for a store manager, to their stores

Who may see what lives in ``<catalog>.<schema>.user_access`` (one row per user and region
or store: ``region = '*'`` for all regions, ``store_id`` empty or ``*`` for the whole region,
a store id for a store manager). It is edited with SQL by the owner; user emails never go
into Git. Users missing from the table see **no rows** (deny by default).

Three catalog-level policies apply the functions to every table whose columns carry the tags,
for everyone in ``account users`` except the identity that runs this code (the deployer,
which builds the tables and must see everything). The order is fixed: tag audit, access
table, functions, policies, and only then the read grants, so data is never readable
without its policies.

With ``enforce=False`` (DEV) the policies are dropped and nothing is granted; the access
table is still created (empty) so the Platform Usage & Governance access page has something to read.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from platform_common.identifiers import qualified_name, validate_identifier

ACCESS_TABLE = "user_access"
VIEWERS = "account users"
SEMANTIC_SCHEMA = "semantic"  # metric views only; what business users query
SEMANTIC_PRIVILEGES = ("USE SCHEMA", "SELECT")
SENSITIVITY_TAG = ("sensitivity", "confidential")
ROW_SCOPE_TAG = ("row_scope", "region")
# A table with a store_id column carries BOTH tags below instead of ROW_SCOPE_TAG on its
# region column: one table can have only one row filter, so the region policy must not match it.
STORE_REGION_TAG = ("row_scope", "store_region")
STORE_TAG = ("row_scope", "store")
MASK_POLICY = "mask_confidential"
FILTER_POLICY = "filter_by_region"
STORE_FILTER_POLICY = "filter_by_store"
MASK_FUNCTION = "cost_mask"
FILTER_FUNCTION = "region_filter"
STORE_FILTER_FUNCTION = "store_filter"
POLICIES = (MASK_POLICY, FILTER_POLICY, STORE_FILTER_POLICY)

# Columns that must carry a tag before anything is granted (lower-case name patterns, SQL LIKE;
# `_` matches one character, so `rent_py` also covers `rent_py` itself). Money and cost
# columns are masked, so a forgotten tag would leak them: any name with cost, margin or profit
# (staff_cost, transport_cost, manpower_cost, labour_cost, unit_cost, gross_margin,
# operating_profit, ...) and the specific confidential measures. Bare words that could also
# name a text column (rent, opex, utilities, marketing) match exactly, plus their `_py`
# prior-year column. A public ratio with such a name (e.g. gross_margin_pct) would be caught
# too: rename it, or tag it, because the mask function takes decimals only.
REQUIRED_TAGS = {
    SENSITIVITY_TAG: (
        "cogs%",
        "%cost%",
        "%margin%",
        "%profit%",
        "opex",
        "opex_py",
        "rent",
        "rent_py",
        "utilities",
        "utilities_py",
        "marketing",
        "marketing_py",
        "stock_value%",
        "%funding%",
        "hourly_rate%",
        "markdown_amount%",
        "points_balance%",
        # rafaksi (supplier compensation): entitlement, claim and settlement amounts
        "%entitlement_amount%",
        "adjustment_amount%",
        "claimed_amount%",
        "approved_amount%",
        "rejected_amount%",
        "settled_amount%",
        "rafaksi_received%",
        # finance (phase 13.8): depreciation, capex, EBITDA and the gift card liability
        "depreciation%",
        "capex%",
        "ebitda%",
        "gift_card_liability%",
        "unclaimed_amount%",
        "outstanding_amount%",
        "short_paid_amount%",
        # cash control (store_ops): over/short and the cash behind it
        "cash_expected%",
        "cash_counted%",
        "cash_difference%",
        "cash_abs_difference%",
        "cash_short_amount%",
        "cash_over_amount%",
        # back margin and open-to-buy (merchandising): supplier income, agreed rebate threshold,
        # budgets (committed / received cost and incremental margin are caught by %cost% / %margin%)
        "income_amount%",
        "income_settled_amount%",
        "listing_fee_amount%",
        "display_fee_amount%",
        "volume_rebate_amount%",
        "rebate_threshold%",
        "otb_budget%",
        "markdown_cogs%",
    ),
    ROW_SCOPE_TAG: ("region",),
    STORE_TAG: ("store_id",),
}
# A `region` column may carry either region tag value (store_region on tables with store_id).
ALTERNATIVE_TAGS = {ROW_SCOPE_TAG: (STORE_REGION_TAG,)}


@dataclass(frozen=True)
class Settings:
    catalog: str
    schema: str = "governance"  # holds the access table and the policy functions
    viewer_schemas: tuple[str, ...] = ("semantic",)  # granted to VIEWERS
    # Revoked from VIEWERS: the tables behind the semantic views. Their columns must still
    # be tagged, because the policies filter and mask them when a view reads them.
    revoked_schemas: tuple[str, ...] = ("gold",)

    def __post_init__(self) -> None:
        for name in (self.catalog, self.schema, *self.viewer_schemas, *self.revoked_schemas):
            validate_identifier(name)
        overlap = set(self.viewer_schemas) & set(self.revoked_schemas)
        if overlap:
            raise ValueError(f"schemas both granted and revoked: {sorted(overlap)}")

    def name(self, obj: str) -> str:
        return qualified_name(self.catalog, self.schema, obj)


def _quoted_principal(principal: str) -> str:
    if "`" in principal or not principal.strip():
        raise ValueError(f"invalid principal {principal!r}")
    return f"`{principal}`"


def _user_rows(settings: Settings) -> str:
    return (
        f"SELECT 1 FROM {settings.name(ACCESS_TABLE)} a "
        "WHERE lower(a.user_email) = lower(current_user())"
    )


def access_table_sql(settings: Settings) -> str:
    return (
        f"CREATE TABLE IF NOT EXISTS {settings.name(ACCESS_TABLE)} ("
        "user_email STRING NOT NULL COMMENT 'Databricks login (email); case-insensitive', "
        "region STRING NOT NULL COMMENT 'Region the user may see, or * for every region', "
        "can_see_cost BOOLEAN NOT NULL COMMENT 'true = COGS and gross margin are visible', "
        "note STRING COMMENT 'Why the access was given (ticket, role)', "
        "granted_at TIMESTAMP COMMENT 'When the row was added', "
        "store_id STRING COMMENT 'Store the user may see (store manager); empty or * = "
        "every store of the region') "
        "COMMENT 'ABAC: who may see which regions, stores and costs. Missing user = no rows. "
        "Edit with SQL; see docs/runbook.md.'"
    )


def store_column_sql(settings: Settings) -> str:
    """Adds the store scope to an access table created before it existed (nullable: an empty
    store_id means the whole region, so existing rows keep their meaning)."""
    return (
        f"ALTER TABLE {settings.name(ACCESS_TABLE)} ADD COLUMNS ("
        "store_id STRING COMMENT 'Store the user may see (store manager); empty or * = "
        "every store of the region')"
    )


def function_sql(settings: Settings) -> list[str]:
    # The parameter is called row_region, not region: inside the subquery an unqualified
    # `region` would resolve to the access table's column and match every row.
    # A row with a store_id grants one store only; region grants (store_id empty or '*') and
    # the all-regions row ('*') keep covering every store.
    whole_region = "(a.store_id IS NULL OR a.store_id = '*')"
    return [
        f"CREATE OR REPLACE FUNCTION {settings.name(FILTER_FUNCTION)}(row_region STRING) "
        "RETURNS BOOLEAN "
        "COMMENT 'ABAC row filter: rows of the regions granted in user_access' "
        f"RETURN EXISTS ({_user_rows(settings)} AND {whole_region} "
        "AND (a.region = '*' OR a.region = row_region))",
        f"CREATE OR REPLACE FUNCTION {settings.name(STORE_FILTER_FUNCTION)}"
        "(row_region STRING, row_store_id STRING) "
        "RETURNS BOOLEAN "
        "COMMENT 'ABAC row filter: rows of the regions or stores granted in user_access' "
        f"RETURN EXISTS ({_user_rows(settings)} AND ("
        "a.region = '*' "
        f"OR ({whole_region} AND a.region = row_region) "
        "OR a.store_id = row_store_id))",
        f"CREATE OR REPLACE FUNCTION {settings.name(MASK_FUNCTION)}(value DECIMAL(38, 2)) "
        "RETURNS DECIMAL(38, 2) "
        "COMMENT 'ABAC column mask: value only for users with can_see_cost' "
        f"RETURN CASE WHEN EXISTS ({_user_rows(settings)} AND a.can_see_cost) THEN value END",
    ]


def policy_sql(settings: Settings, exempt: str) -> list[str]:
    target = f"TO {_quoted_principal(VIEWERS)} EXCEPT {_quoted_principal(exempt)}"
    catalog = qualified_name(settings.catalog)
    (s_key, s_value), (r_key, r_value) = SENSITIVITY_TAG, ROW_SCOPE_TAG
    (sr_key, sr_value), (st_key, st_value) = STORE_REGION_TAG, STORE_TAG
    return [
        f"CREATE OR REPLACE POLICY {MASK_POLICY} ON CATALOG {catalog} "
        "COMMENT 'Mask confidential columns (costs) unless user_access allows them' "
        f"COLUMN MASK {settings.name(MASK_FUNCTION)} {target} FOR TABLES "
        f"MATCH COLUMNS has_tag_value('{s_key}', '{s_value}') AS c ON COLUMN c",
        f"CREATE OR REPLACE POLICY {FILTER_POLICY} ON CATALOG {catalog} "
        "COMMENT 'Only rows of the regions granted in user_access (none if not listed)' "
        f"ROW FILTER {settings.name(FILTER_FUNCTION)} {target} FOR TABLES "
        f"MATCH COLUMNS has_tag_value('{r_key}', '{r_value}') AS r USING COLUMNS (r)",
        f"CREATE OR REPLACE POLICY {STORE_FILTER_POLICY} ON CATALOG {catalog} "
        "COMMENT 'Only rows of the regions or stores granted in user_access (none if not listed)' "
        f"ROW FILTER {settings.name(STORE_FILTER_FUNCTION)} {target} FOR TABLES "
        f"MATCH COLUMNS has_tag_value('{sr_key}', '{sr_value}') AS r, "
        f"has_tag_value('{st_key}', '{st_value}') AS s USING COLUMNS (r, s)",
    ]


def drop_policy_sql(settings: Settings, existing: Iterable[str]) -> list[str]:
    """DROP for this module's policies that exist (DROP POLICY has no IF EXISTS)."""
    catalog = qualified_name(settings.catalog)
    present = set(existing)
    return [f"DROP POLICY {p} ON CATALOG {catalog}" for p in POLICIES if p in present]


def grant_sql(settings: Settings) -> list[str]:
    viewers = _quoted_principal(VIEWERS)
    statements = [f"GRANT USE CATALOG ON CATALOG {qualified_name(settings.catalog)} TO {viewers}"]
    for schema in settings.viewer_schemas:
        name = qualified_name(settings.catalog, schema)
        statements.append(f"GRANT USE SCHEMA, SELECT ON SCHEMA {name} TO {viewers}")
    for schema in settings.revoked_schemas:
        name = qualified_name(settings.catalog, schema)
        statements.append(f"REVOKE ALL PRIVILEGES ON SCHEMA {name} FROM {viewers}")
    return statements


def schema_sql(settings: Settings) -> list[str]:
    """Create the viewer schemas that are not made by the bootstrap script (idempotent)."""
    return [
        f"CREATE SCHEMA IF NOT EXISTS {qualified_name(settings.catalog, schema)}"
        for schema in settings.viewer_schemas
    ]


def untagged_columns_sql(settings: Settings) -> str:
    """Columns in the viewer schemas, or behind them (revoked schemas), that match
    REQUIRED_TAGS but lack the tag."""
    schemas = ", ".join(f"'{s}'" for s in (*settings.viewer_schemas, *settings.revoked_schemas))
    checks = []
    for (key, value), patterns in REQUIRED_TAGS.items():
        like = " OR ".join(f"lower(c.column_name) LIKE '{p}'" for p in patterns)
        accepted = " OR ".join(
            f"(g.tag_name = '{k}' AND g.tag_value = '{v}')"
            for k, v in ((key, value), *ALTERNATIVE_TAGS.get((key, value), ()))
        )
        checks.append(
            f"SELECT c.table_schema, c.table_name, c.column_name, '{key}={value}' AS missing "
            f"FROM {qualified_name(settings.catalog)}.information_schema.columns c "
            f"JOIN {qualified_name(settings.catalog)}.information_schema.tables t "
            "ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
            f"WHERE c.table_schema IN ({schemas}) AND t.table_type IN ('MANAGED', 'EXTERNAL') "
            f"AND ({like}) AND NOT EXISTS ("
            f"SELECT 1 FROM {qualified_name(settings.catalog)}.information_schema.column_tags g "
            "WHERE g.schema_name = c.table_schema AND g.table_name = c.table_name "
            f"AND g.column_name = c.column_name AND ({accepted}))"
        )
    return " UNION ALL ".join(checks) + " ORDER BY 1, 2, 3"


class UntaggedColumns(RuntimeError):
    """A column that must be protected has no tag; nothing was granted."""


def apply(
    spark: Any,
    settings: Settings,
    enforce: bool,
    log: Callable[[str], None] = print,
) -> list[str]:
    """Apply (or, with ``enforce=False``, remove) the ABAC setup; returns the SQL run."""
    run: list[str] = []

    def execute(statements: Iterable[str]) -> None:
        for statement in statements:
            spark.sql(statement)
            run.append(statement)

    if not enforce:
        # The (empty) access table still exists, so the access page has something to read.
        execute([access_table_sql(settings)])
        shown = spark.sql(f"SHOW POLICIES ON CATALOG {qualified_name(settings.catalog)}")
        execute(drop_policy_sql(settings, (str(row[0]) for row in shown.collect())))
        log(f"{settings.catalog}: ABAC not enforced; policies removed, no grants changed")
        return run

    missing = [tuple(row) for row in spark.sql(untagged_columns_sql(settings)).collect()]
    if missing:
        lines = "\n  ".join(f"{s}.{t}.{c}: needs {m}" for s, t, c, m in missing)
        raise UntaggedColumns(f"untagged columns, nothing granted:\n  {lines}")

    exempt = str(spark.sql("SELECT current_user()").collect()[0][0])
    execute([access_table_sql(settings)])
    described = spark.sql(f"DESCRIBE TABLE {settings.name(ACCESS_TABLE)}").collect()
    columns = {str(row[0]).lower() for row in described}
    if "store_id" not in columns:
        execute([store_column_sql(settings)])
    execute(schema_sql(settings))
    execute(function_sql(settings))
    execute(policy_sql(settings, exempt))
    execute(grant_sql(settings))
    log(
        f"{settings.catalog}: ABAC enforced for {VIEWERS} (except the deployer); "
        f"read access to {', '.join(settings.viewer_schemas)} only"
    )
    return run
