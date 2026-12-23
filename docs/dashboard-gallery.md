# Dashboard gallery

One page of each dashboard in PROD. The data is synthetic. Business dashboards show the last three
complete months against last year. All pages and filters are in the [dashboard guide](dashboards.md).

## Retail Overview

KPIs of every division against their target, and the store health score. Page *Overview*, project [retail_overview](../projects/retail_overview/README.md).

![Retail Overview: Overview](images/dashboards/retail-overview.png)

## Sales & Store Performance

Net sales, same-store growth and margin against last year, by region, store and category. Page *Sales*, project [sales](../projects/sales/README.md).

![Sales & Store Performance: Sales](images/dashboards/sales.png)

## Finance

Net sales against last year and budget, margins and operating profit per store. Page *Profit & loss*, project [finance](../projects/finance/README.md).

![Finance: Profit & loss](images/dashboards/finance.png)

## Inventory

Stock on hand, days of cover and stockouts. Page *Stock*, project [inventory](../projects/inventory/README.md).

![Inventory: Stock](images/dashboards/inventory.png)

## Merchandising & Pricing

Promotion sales, discount cost, supplier funding and uplift. Page *Promotions*, project [merchandising](../projects/merchandising/README.md).

![Merchandising & Pricing: Promotions](images/dashboards/merchandising.png)

## Supply Chain

Fill rate, on time in full (OTIF) for stores and suppliers, online dispatch time. Page *Overview*, project [scm](../projects/scm/README.md).

![Supply Chain: Overview](images/dashboards/supply-chain.png)

## Store Operations

Labour hours and cost against sales and visitors. Page *Labour & staffing*, project [store_ops](../projects/store_ops/README.md).

![Store Operations: Labour & staffing](images/dashboards/store-operations.png)

## Customer & Loyalty

Members, their share of sales and customer satisfaction. Page *Overview*, project [crm](../projects/crm/README.md).

![Customer & Loyalty: Overview](images/dashboards/customer-loyalty.png)

## Demand Forecast

Units and sales expected in the next four weeks against the same weeks last year. Page *Next weeks*, project [forecasting](../projects/forecasting/README.md).

![Demand Forecast: Next weeks](images/dashboards/demand-forecast.png)

## Platform Ops

Job runs, data freshness and failing quality rules, with a morning checklist. Admins only. Page *Overview*, project [platform_ops](../projects/platform_ops/README.md).

![Platform Ops: Overview](images/dashboards/platform-ops.png)

## Platform Usage & Governance

Compute cost at list price per product, project and environment. Admins only. Page *Usage & cost*, project [platform_ops](../projects/platform_ops/README.md).

![Platform Usage & Governance: Usage & cost](images/dashboards/platform-usage-governance.png)

## Update a picture

1. Open the published dashboard in PROD and choose **Download as PDF** in the menu.
2. Crop the page to the KPI cards and charts, about 1800 px wide, and save it as PNG under the same name in
   `docs/images/dashboards/`.
3. This repository is public: leave out pages that show e-mail addresses (Platform Usage & Governance, and every
   *About* page, which names the owner).
