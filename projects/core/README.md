# core project

**Shared master data for every domain.** core ingests stores and products from Neon and
publishes the dimensions the other domains join: `gold.dim_store`, `gold.dim_product` and
`gold.dim_date`. No dashboard, no metric view.

## Quick start

```bash
bash scripts/bundle.sh core dev deploy
bash scripts/bundle.sh core dev run      # run core_daily once (before sales)
.venv/Scripts/python -m pytest shared/tests/test_projects.py projects/core
```

## What runs

**Job `core_daily`**: 05:45 UTC, before every domain job (paused in DEV).
`ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` →
`quality_checks` (dimensions not empty, one current row per key, full calendar).

| Layer | Table | How it is written |
|---|---|---|
| bronze | `core_pos_stores` | overwrite: full snapshot of `pos.stores` |
| bronze | `core_pos_products` | update by `updated_at`, merged on `product_id` |
| silver | `core_stores`, `core_products` | merge: current state |
| silver | `core_stores_history`, `core_products_history` | scd2: one row per version |
| gold | `dim_store`, `dim_product` | replace: SCD Type 2 (`valid_from`, `valid_to`, `is_current`) |
| gold | `dim_date` | replace: 2024-01-01 to 2027-12-31, with `ly_date` and `month_ly` |

## Rules for the domains

* Join `is_current` for today's attributes (what the dashboards show), or the version valid
  on a day: `valid_from <= day AND (valid_to IS NULL OR day < valid_to)`.
* Read only `gold.dim_*`, never core's silver ([data contracts](../../docs/data-contracts.md)).
* Phase 3 moves the source to the Neon `mdm` schema and adds `dim_brand`, `dim_supplier`,
  `dim_dc`, `dim_transporter` and `dim_customer`.

## Access (PROD)

`dim_store.region` is tagged `row_scope = region` (users see their regions);
`dim_product.unit_cost` is **confidential** (empty without cost access).
