# inventory project

Store inventory: stock on hand, days of cover, stockouts and turnover per store, product and
category, from the back-office stock movements the Neon simulator derives from the POS sales.

* **Bundle:** `inventory`, targets `dev` (catalog `dev`, bronze = frozen copy of PROD; tables
  PROD does not have yet are read from Neon) and `prod` (catalog `prod`, ingests from Neon).
* **Job `inventory_daily`** (`[dev] …` in dev): daily 06:30 UTC, after `sales_daily`, paused in
  dev. `ingest_neon` → `build_silver` → `dq_silver` (gate) → `build_gold` → `data_quality` +
  `publish_metric_views` → `quality_checks` (gold closing stock = source stock on hand).
  Failures email the deploying user.
* **Dashboard `Inventory`**: page *Inventory* (filters month, region, category; KPI cards,
  average stock and units sold per month, days of cover by category, stockout rate by
  store, period and current-stock tables) and *About*.

| Layer | Tables | Write mode |
|---|---|---|
| bronze | `inventory_stock_movements` | **append** by `created_at`, insert-only on `movement_id` |
| bronze | `inventory_stock_on_hand` | **update** by `updated_at`, merged on store and product |
| silver | `inventory_stock_movements`, `inventory_stock_on_hand` | merge on keys |
| gold | `inventory_store_product_daily` | replace: closing stock per store, product and day (running sum of movements, every day) |
| gold | metric view `inventory_metrics` | `CREATE OR REPLACE VIEW … WITH METRICS` |

**Depends on sales:** gold joins `silver.sales_stores` and `silver.sales_products` (current
store and product data, incl. unit cost), and the DQ rules check the references against them.

**KPIs** (metric view, stock is semi-additive):

| KPI | Definition |
|---|---|
| Stock on hand | closing stock on the latest day |
| Stock value | stock on hand × current unit cost (**confidential**: ABAC mask) |
| Average stock | closing stock per day, averaged over the days |
| Days of cover | average stock ÷ average units sold per day |
| Stockout rate | store-product-days with closing stock ≤ 0 ÷ all store-product-days |
| Inventory turnover | units sold ÷ average stock |

**Access (ABAC):** `region` is tagged `row_scope = region` and `stock_value` is tagged
`sensitivity = confidential`, so PROD users see only their regions and stock value only with
cost access.

Run the tests with `pytest projects/inventory`.
