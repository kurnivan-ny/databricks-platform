# core project

**Shared master data for every domain.** core ingests the Neon `mdm` schema and publishes the dimensions
every other project joins. Dashboard: none. Metric views: none.

## Quick start

```bash
bash scripts/bundle.sh core dev deploy
bash scripts/bundle.sh core dev run      # core_daily, before sales
.venv/Scripts/python -m pytest shared/tests/test_projects.py projects/core
```

## Sources (Neon `mdm` into bronze)

| Bronze table | Load |
|---|---|
| `core_mdm_stores`, `core_mdm_products`, `core_mdm_distribution_centers`, `core_mdm_suppliers`, `core_mdm_brands`, `core_mdm_transporters` | update by `updated_at`, merged on the key |
| `core_mdm_holidays`, `core_mdm_fiscal_calendar` | overwrite: full snapshot every run |

## Gold tables

| Table | Content |
|---|---|
| `dim_store`, `dim_product` | SCD Type 2 (`valid_from`, `valid_to`, `is_current`); silver keeps `core_stores_history` and `core_products_history` |
| `dim_dc`, `dim_supplier`, `dim_brand`, `dim_transporter` | current state, no history |
| `dim_date` | 2024-01-01 to 2027-12-31: `ly_date`, `month_ly`, the fiscal calendar and the holiday attributes ([below](#calendar)) |

Silver: `core_stores`, `core_products` (merge), the four small dimensions, `core_holidays`, `core_fiscal_calendar`.

## Rules for the domains

* Read only `gold.dim_*`, never core's silver ([data contracts](../../docs/data-contracts.md)).
* For today's attributes join `is_current`; for a past day use `valid_from <= day AND (valid_to IS NULL OR day < valid_to)`.
* `dim_store.is_virtual` and `store_type` mark the online store `S900` (no shelf area, never comparable, never in store KPIs).
* `dim_product.shelf_life_days` (NULL = does not expire) and `is_perishable` come from the source; a change opens a new product version.
* `dim_brand.is_own_brand` marks private labels; `dim_product.is_own_brand` is the brand's current value (not versioned).
* `dim_customer` is built by [crm](../crm/README.md) because a project ingests one Neon schema.

## How it runs

Job `core_daily` is the first task of `retail_daily` ([orchestration](../orchestration/README.md)). Tasks:
`ingest_neon`, `build_silver`, `dq_silver` (gate), `build_gold`, `data_quality`, `quality_checks`.

**Checks:** dimensions not empty, one current row per key, a full calendar, `dim_date` fiscal columns equal the source, every holiday date is in `dim_date`, one Lebaran day 1 per year.

## Calendar

Fiscal and holiday logic lives in the source (`mdm.fiscal_calendar`, `mdm.holidays`); `gold/dim_date.sql` only joins it. Both cover 2025-2027, so those columns are **NULL for 2024** (`has_calendar_source` = false).

| Group | Columns |
|---|---|
| Fiscal | fiscal year = calendar year; weeks Monday to Sunday (`fiscal_week`, `fiscal_week_year`: group by the week year at New Year); 4-5-4 periods (`period_454`, `quarter_454`, `week_of_period_454`); `comparable_date_ly` = same fiscal week and weekday last year |
| Holidays | `holiday_name` (main one), `holiday_names`, `holiday_codes`, `is_holiday`, `is_store_closed`, `is_reduced_hours`, `is_ramadan`, `is_lebaran`, `is_cuti_bersama`, `is_school_holiday`, `is_back_to_school`, `is_harbolnas` + `harbolnas_event`, `is_payday_window` (day 25 to 5), `is_tanggal_tua` (18 to 24), `is_thr_window` (14 to 7 days before Lebaran) |
| `season` | `LEBARAN` (Idul Fitri day 1 to 7), `POST_LEBARAN` (8 to 21), `RAMADAN`, `HARBOLNAS`, `DECEMBER`, else `NORMAL` |
| Holiday-aligned YoY | Lebaran moves about 11 days earlier each year. `lebaran_day_offset` is the day relative to Idul Fitri day 1 (-45 to +21) and `lebaran_aligned_date_ly` is last year's day with the same offset (NULL for 2025). Use it inside the Ramadan and Lebaran season and `comparable_date_ly` outside it |

## Access (PROD)

`dim_store.region` carries the `region` row scope (store-level tags: [governance](../governance/README.md)); `dim_product.unit_cost` is **confidential**.
