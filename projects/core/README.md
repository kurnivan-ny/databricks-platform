# core project

**Shared master data for every domain.** core ingests stores and products from Neon and
publishes the dimensions the other domains join: `gold.dim_store`, `gold.dim_product`,
`gold.dim_date` and the supply-chain dimensions `dim_dc`, `dim_supplier`, `dim_brand` and
`dim_transporter`. No dashboard, no metric view.

## Quick start

```bash
bash scripts/bundle.sh core dev deploy
bash scripts/bundle.sh core dev run      # run core_daily once (before sales)
.venv/Scripts/python -m pytest shared/tests/test_projects.py projects/core
```

## What runs

**Job `core_daily`**: the first task of the daily batch `retail_daily` (see [orchestration](../orchestration/README.md); its own 05:45 schedule is paused).
`ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` →
`quality_checks` (dimensions not empty, one current row per key, full calendar).

| Layer | Table | How it is written |
|---|---|---|
| bronze | `core_mdm_stores`, `core_mdm_products`, `core_mdm_distribution_centers`, `core_mdm_suppliers`, `core_mdm_brands`, `core_mdm_transporters` | update by `updated_at`, merged on the key (source schema `mdm`) |
| bronze | `core_mdm_holidays`, `core_mdm_fiscal_calendar` | overwrite: full snapshot every run (phase 13.1, 215 and 1,095 rows) |
| silver | `core_holidays`, `core_fiscal_calendar` | replace: cleaned copy of the calendars |
| silver | `core_stores`, `core_products` | merge: current state |
| silver | `core_stores_history`, `core_products_history` | scd2: one row per version |
| gold | `dim_store`, `dim_product` | replace: SCD Type 2 (`valid_from`, `valid_to`, `is_current`) |
| silver / gold | `core_dcs`, `core_suppliers`, `core_brands`, `core_transporters` / `dim_dc`, `dim_supplier`, `dim_brand`, `dim_transporter` | merge / replace: current state, no history (phase 4) |
| gold | `dim_date` | replace: 2024-01-01 to 2027-12-31, with `ly_date`, `month_ly`, the fiscal calendar and the holiday attributes (see Calendar) |

## Rules for the domains

* Join `is_current` for today's attributes (what the dashboards show), or the version valid
  on a day: `valid_from <= day AND (valid_to IS NULL OR day < valid_to)`.
* Read only `gold.dim_*`, never core's silver ([data contracts](../../docs/data-contracts.md)).
* `dim_store.is_virtual` / `store_type` mark the online store `S900` (no shelf area; never comparable, never in store KPIs).
* `dim_product.shelf_life_days` (NULL = does not expire) and `is_perishable` come from the source (phase 12). A shelf-life change opens a new product version.
* `dim_brand.is_own_brand` and `dim_product.is_own_brand` mark private labels (phase 13.1). The product flag is the brand's current value on every product version (not versioned: a brand's label status is not expected to change; a product that moves brand is a new version through `brand_id`).
* Phase 3 reads the Neon `mdm` schema; phase 4 adds `dim_dc`, `dim_supplier`, `dim_brand` and
  `dim_transporter`; `dim_customer` comes with CRM.

## Calendar (phase 13.1)

Fiscal and holiday logic lives in the **source** (`mdm.fiscal_calendar`, `mdm.holidays`, written by
the simulator) and is only joined into `gold.dim_date` by `gold/dim_date.sql`. No dates are
hard-coded. Both tables cover 2025-2027: every column that comes from them is **NULL for the 2024 rows**
(`has_calendar_source` = false).

* **Fiscal**: fiscal year = calendar year (finance stays monthly). Weeks run Monday to Sunday
  (`fiscal_week`, `fiscal_week_year`: group by the week year at New Year), 4-5-4 periods
  (`period_454`, `quarter_454`, `week_of_period_454`), `comparable_date_ly` = same fiscal week and weekday last year.
* **Holidays**: `holiday_name` (main one: store closed, then religious, national, shopping event),
  `holiday_names` / `holiday_codes` (all), `is_holiday` (religious or national day off),
  `is_store_closed`, `is_reduced_hours`, `is_ramadan`, `is_lebaran`, `is_cuti_bersama`, `is_school_holiday`,
  `is_back_to_school`, `is_harbolnas` + `harbolnas_event` (9.9, 11.11, 12.12), `is_payday_window`
  (day 25 to 5, tanggal muda), `is_tanggal_tua` (18 to 24), `is_thr_window` (14 to 7 days before Lebaran).
* **`season`**: `LEBARAN` (Idul Fitri day 1 to day 7), `POST_LEBARAN` (day 8 to 21), `RAMADAN`
  (start of Ramadan to the day before Idul Fitri), `HARBOLNAS`, `DECEMBER`, else `NORMAL`.
* **Holiday-aligned YoY**: Lebaran moves about 11 days earlier each year, so the same date or weekday
  last year compares Lebaran with a normal week. `lebaran_day_offset` is the day relative to Idul Fitri
  day 1 (-45 to +21, else NULL) and `lebaran_aligned_date_ly` is last year's day with the same offset.
  Use `lebaran_aligned_date_ly` inside the Ramadan / Lebaran season and `comparable_date_ly` (or `ly_date`)
  outside it. 2025 has no aligned date (the source has no 2024 Lebaran). A last-year measure that does
  this switch belongs to phase 13.2 (sales): join the fact to `dim_date` on `date`, then to the fact again on
  `COALESCE(lebaran_aligned_date_ly, comparable_date_ly)`.
* Checks (`quality_checks`): the source covers 2025-2027 once, `dim_date` fiscal columns equal the source,
  every holiday date is in `dim_date`, the aligned date has the same offset, one Lebaran day 1 per year.

## Access (PROD)

`dim_store.region` is tagged `row_scope = region` (users see their regions);
`dim_product.unit_cost` is **confidential** (empty without cost access).
