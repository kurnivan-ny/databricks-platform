#!/usr/bin/env bash
# One-time (idempotent) setup of the DEV Databricks workspace: catalog `dev`, the shared
# schemas and the secret scope `neon-dev` (and checks the Delta Sharing catalog `prod_share`). Safe to run again: existing objects are kept.
#
#   scripts/setup_dev_workspace.sh
#
# Auth: the CLI profile $DATABRICKS_DEV_PROFILE (default "dev"), the same one bundle.sh
# uses for the dev target. It creates nothing in the PROD workspace. It never asks for or
# prints Neon values: it only prints the commands you run yourself to store them.
set -euo pipefail

PROFILE="${DATABRICKS_DEV_PROFILE:-dev}"
CATALOG=dev
SCOPE=neon-dev
db() { databricks --profile "$PROFILE" "$@"; }

command -v databricks >/dev/null || { echo "error: Databricks CLI not found (scripts/install_databricks_cli.sh)" >&2; exit 1; }
db current-user me >/dev/null || { echo "error: profile '$PROFILE' does not work (databricks configure --profile $PROFILE)" >&2; exit 1; }

echo "==> catalog $CATALOG"
if db catalogs get "$CATALOG" >/dev/null 2>&1; then
  echo "exists"
else
  # Free Edition cannot create managed catalogs through the API: do it in the UI instead.
  if db catalogs create "$CATALOG" --comment "DEV environment (own workspace)" >/dev/null 2>&1; then
    echo "created"
  else
    echo "error: catalog '$CATALOG' is missing and the CLI cannot create it on Free Edition." >&2
    echo "Create it in the UI: Catalog -> Create catalog -> name '$CATALOG', Default Storage." >&2
    echo "Then run this script again." >&2
    exit 1
  fi
fi

# Same schemas as scripts/bootstrap_uc.sql (shared by all projects: a bundle destroy must
# never drop a schema another project uses). The ops tables are created by the first job run.
create_schema() {
  echo "==> schema $CATALOG.$1"
  if db schemas get "$CATALOG.$1" >/dev/null 2>&1; then
    echo "exists"
  else
    db schemas create "$1" "$CATALOG" --comment "$2" >/dev/null
    echo "created"
  fi
}
create_schema bronze     "Raw copies of the source systems (all projects)."
create_schema silver     "Cleaned, conformed data (all projects)."
create_schema gold       "Business measures and metric views (all projects)."
create_schema semantic   "Metric views only; business users are granted this schema."
create_schema ops        "Platform operations: ingestion runs, watermarks, schema changes, data quality."
create_schema governance "Access control: ABAC access table and policy functions (owner only)."

echo "==> catalog prod_share (Delta Sharing of PROD bronze)"
if db catalogs get prod_share >/dev/null 2>&1; then
  echo "exists"
else
  echo "missing: set it up before the first job run (see below)"
fi

echo "==> secret scope $SCOPE"
if db secrets list-scopes 2>/dev/null | grep -qw "$SCOPE"; then
  echo "exists"
else
  db secrets create-scope "$SCOPE"
  echo "created"
fi

cat <<NEXT

Next: store the read-only Neon login in the scope (you type the values; password is asked).
Same login as the PROD scope neon-prod (lakehouse_ro on the Neon branch main).

  databricks --profile $PROFILE secrets put-secret $SCOPE host      --string-value <neon host>
  databricks --profile $PROFILE secrets put-secret $SCOPE database  --string-value <database>
  databricks --profile $PROFILE secrets put-secret $SCOPE user      --string-value <user>
  databricks --profile $PROFILE secrets put-secret $SCOPE password

Bronze comes from PROD through Delta Sharing (catalog prod_share). Set it up once in the UI:
  1. PROD: enable external sharing on the metastore; create share prod_bronze = schema prod.bronze.
  2. DEV: copy the metastore sharing identifier; in PROD create recipient dev_workspace
     (type Databricks, that identifier) and grant it SELECT on the share.
  3. DEV: create the catalog from the share:
     databricks --profile $PROFILE catalogs create prod_share --provider-name <provider> --share-name prod_bronze
Create prod_share before the first job run (docs/runbook.md#dev-workspace).

Then add the GitHub secrets DEV_DATABRICKS_HOST and DEV_DATABRICKS_TOKEN (docs/runbook.md#dev-workspace).
NEXT
