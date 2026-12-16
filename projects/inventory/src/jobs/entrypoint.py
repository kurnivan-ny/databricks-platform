"""Job entry point of the inventory bundle (shared commands: platform_common.job_entrypoint).

    python entrypoint.py <command> --catalog dev [options]

Shared commands (ingest, build-tables, data-quality, publish-metric-views) live in
``platform_common.job_entrypoint``. This file only finds the code and adds the commands
that belong to inventory:

  quality-checks        reconcile gold closing stock (stores, DCs) with the source's stock on hand,
                        and shrink, counts and lost sales (gold) with silver; stock health (aged,
                        overstock, core SKUs, negative stock) with the stock-day fact and silver
                        movements, and the weekly expiry checks (stores, DCs) with silver

The same file runs locally (repo checkout) and in a serverless job, where the bundle
syncs ``projects/inventory`` and ``shared/python`` under ``${workspace.file_path}``.
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT = "inventory"
PROJECT_REL = Path("projects") / PROJECT


def _files_root(argv: list[str]) -> str | None:
    for i, arg in enumerate(argv):
        if arg.startswith("--files-root="):
            return arg.split("=", 1)[1]
        if arg == "--files-root" and i + 1 < len(argv):
            return argv[i + 1]
    return None


def _bootstrap(files_root: str | None) -> Path:
    """Put the project's ``src`` and ``shared/python`` on sys.path; return the project dir."""
    roots = []
    if files_root:
        roots.append(Path(files_root))
    if "__file__" in globals():
        roots.append(Path(__file__).resolve().parents[4])  # .../projects/<p>/src/jobs/x.py
    for root in roots:
        project, shared = root / PROJECT_REL, root / "shared" / "python"
        if (project / "src").is_dir() and (shared / "platform_common").is_dir():
            for path in (project / "src", shared):
                if str(path) not in sys.path:
                    sys.path.insert(0, str(path))
            return project
    raise RuntimeError(f"cannot locate project sources under any of {roots}")


def loss_checks(catalog: str, silver_schema: str, gold_schema: str) -> list:
    """Phase 8/12: gold shrink, scrap, counts and lost sales add up to silver."""
    from platform_common.identifiers import qualified_name
    from platform_common.quality import Check, expect_positive, expect_zero

    loss = qualified_name(catalog, gold_schema, "fct_inventory_loss_day")
    moves = qualified_name(catalog, silver_schema, "inventory_stock_movements")
    counts = qualified_name(catalog, silver_schema, "inventory_stock_counts")
    lost = qualified_name(catalog, silver_schema, "inventory_lost_sales")
    stores = qualified_name(catalog, gold_schema, "dim_store")
    dcs = qualified_name(catalog, gold_schema, "dim_dc")
    dc_stock = qualified_name(catalog, gold_schema, "fct_inventory_dc_stock_day")
    return [
        Check("loss_fact_not_empty", f"SELECT COUNT(*) FROM {loss}", expect_positive()),
        Check(
            "shrink_and_damage_match_silver",
            f"SELECT ABS((SELECT SUM(shrink_units) FROM {loss}) "
            f"- (SELECT COALESCE(SUM(-quantity), 0) FROM {moves} "
            "WHERE location_type = 'STORE' AND movement_type = 'SHRINK')) "
            f"+ ABS((SELECT SUM(damage_units) FROM {loss}) "
            f"- (SELECT COALESCE(SUM(-quantity), 0) FROM {moves} "
            "WHERE location_type = 'STORE' AND movement_type = 'DAMAGE'))",
            expect_zero(),
            "gold shrink and damage units = silver SHRINK and DAMAGE movements of stores",
        ),
        Check(
            "scrap_matches_silver",
            f"SELECT ABS((SELECT SUM(scrap_units) FROM {loss}) "
            f"- (SELECT COALESCE(SUM(-quantity), 0) FROM {moves} "
            "WHERE location_type = 'STORE' AND movement_type = 'SCRAP')) "
            f"+ ABS((SELECT SUM(scrap_units) FROM {dc_stock}) "
            f"- (SELECT COALESCE(SUM(-m.quantity), 0) FROM {moves} AS m "
            f"JOIN {dcs} AS d ON d.dc_id = m.location_id "
            "WHERE m.location_type = 'DC' AND m.movement_type = 'SCRAP'))",
            expect_zero(),
            "gold scrap units (stores and DCs) = silver SCRAP movements of stores and DCs",
        ),
        Check(
            "count_adjustments_match_silver",
            f"SELECT ABS((SELECT SUM(count_adj_units) FROM {loss}) "
            f"- (SELECT COALESCE(SUM(quantity), 0) FROM {moves} "
            "WHERE location_type = 'STORE' AND movement_type = 'COUNT_ADJ'))",
            expect_zero(),
            "gold count adjustments = silver COUNT_ADJ movements of stores",
        ),
        Check(
            "count_difference_equals_adjustment",
            f"SELECT ABS((SELECT COALESCE(SUM(difference), 0) FROM {counts} "
            "WHERE location_type = 'STORE') "
            f"- (SELECT COALESCE(SUM(quantity), 0) FROM {moves} "
            "WHERE location_type = 'STORE' AND movement_type = 'COUNT_ADJ'))",
            expect_zero(),
            "units counted above or below the system = units booked as COUNT_ADJ",
        ),
        Check(
            "count_lines_match_silver",
            f"SELECT ABS((SELECT SUM(count_lines) FROM {loss}) "
            f"- (SELECT COUNT(*) FROM {counts} WHERE location_type = 'STORE')) "
            f"+ ABS((SELECT SUM(count_matched_lines) FROM {loss}) "
            f"- (SELECT COUNT(*) FROM {counts} WHERE location_type = 'STORE' "
            "AND counted_qty = system_qty))",
            expect_zero(),
            "gold counted and matched lines = silver stock counts of stores",
        ),
        Check(
            "lost_units_match_silver",
            f"SELECT ABS((SELECT SUM(lost_units) FROM {loss}) "
            f"- (SELECT COALESCE(SUM(l.lost_units), 0) FROM {lost} AS l "
            f"JOIN {stores} AS s ON s.store_id = l.store_id "
            "AND s.is_current AND NOT s.is_virtual))",
            expect_zero(),
            "gold lost units = silver lost sales of physical stores "
            "(the online store S900 books DC-shipped orders)",
        ),
    ]


def health_checks(catalog: str, silver_schema: str, gold_schema: str) -> list:
    """Phase 13.3: stock health (aged, overstock, core SKUs, negative stock) ties back to the stock
    day fact and to the silver movements, and the weekly expiry checks to silver."""
    from platform_common.identifiers import qualified_name
    from platform_common.quality import Check, expect_positive, expect_zero

    health = qualified_name(catalog, gold_schema, "fct_inventory_health_day")
    stock = qualified_name(catalog, gold_schema, "fct_inventory_stock_day")
    products = qualified_name(catalog, gold_schema, "dim_product")
    stores = qualified_name(catalog, gold_schema, "dim_store")
    dcs = qualified_name(catalog, gold_schema, "dim_dc")
    moves = qualified_name(catalog, silver_schema, "inventory_stock_movements")
    silver_checks = qualified_name(catalog, silver_schema, "inventory_expiry_checks")
    store_expiry = qualified_name(catalog, gold_schema, "fct_inventory_expiry_week")
    dc_expiry = qualified_name(catalog, gold_schema, "fct_inventory_dc_expiry_week")
    dc_stock = qualified_name(catalog, gold_schema, "fct_inventory_dc_stock_day")
    return [
        Check("health_fact_not_empty", f"SELECT COUNT(*) FROM {health}", expect_positive()),
        Check(
            "health_matches_stock_day",
            f"SELECT ABS((SELECT COUNT(*) FROM {health}) - (SELECT COUNT(*) FROM {stock})) "
            f"+ ABS((SELECT COALESCE(SUM(closing_stock), 0) FROM {health} WHERE is_latest) "
            f"- (SELECT COALESCE(SUM(closing_stock), 0) FROM {stock} WHERE is_latest)) "
            f"+ ABS((SELECT COUNT(*) FROM {health} WHERE closing_stock < 0) "
            f"- (SELECT COUNT(*) FROM {stock} WHERE closing_stock < 0))",
            expect_zero(),
            "health rows, latest closing stock and negative-stock days = the stock-day fact",
        ),
        Check(
            "aged_stock_matches_silver_movements",
            # aged over 90 days on the latest day, recomputed from the movements: closing stock > 0
            # and no SALE for over 90 days (a pair that never sold counts from its first movement)
            f"SELECT ABS((SELECT COALESCE(SUM(aged_units_90), 0) FROM {health} WHERE is_latest) "
            "- (SELECT COALESCE(SUM(g.closing_stock), 0) "
            f"FROM {stock} AS g JOIN (SELECT location_id AS store_id, product_id, "
            "MAX(CASE WHEN movement_type = 'SALE' AND quantity < 0 THEN business_date END) "
            "AS last_sale, MIN(business_date) AS first_date "
            f"FROM {moves} WHERE location_type = 'STORE' GROUP BY location_id, product_id) AS m "
            "ON m.store_id = g.store_id AND m.product_id = g.product_id "
            "WHERE g.is_latest AND g.closing_stock > 0 "
            "AND datediff(g.business_date, COALESCE(m.last_sale, m.first_date)) > 90))",
            expect_zero(),
            "aged units (over 90 days) on the latest day = stock-day stock with no SALE movement "
            "for over 90 days, recomputed from silver",
        ),
        Check(
            "overstock_matches_stock_day",
            f"SELECT ABS((SELECT COALESCE(SUM(overstock_units), 0) FROM {health}) "
            "- (SELECT COALESCE(SUM(closing_stock), 0) FROM (SELECT closing_stock, "
            "SUM(units_sold) OVER (PARTITION BY store_id, product_id ORDER BY business_date "
            "ROWS BETWEEN 27 PRECEDING AND CURRENT ROW) AS sold_28d, "
            "COUNT(1) OVER (PARTITION BY store_id, product_id ORDER BY business_date "
            f"ROWS BETWEEN 27 PRECEDING AND CURRENT ROW) AS window_days FROM {stock}) "
            "WHERE closing_stock > 0 AND window_days = 28 AND sold_28d > 0 "
            "AND closing_stock * 28 > 60 * sold_28d))",
            expect_zero(),
            "overstock units = stock-day stock where days of cover (28-day sales) exceed 60",
        ),
        Check(
            "core_skus_cover_every_selling_category",
            "SELECT ABS((SELECT COUNT(*) FROM (SELECT h.store_id, p.category "
            f"FROM {health} AS h JOIN {products} AS p ON p.product_id = h.product_id "
            "AND p.is_current WHERE h.is_latest AND h.is_core_sku "
            "GROUP BY h.store_id, p.category)) "
            "- (SELECT COUNT(*) FROM (SELECT sd.store_id, p.category "
            f"FROM {stock} AS sd JOIN {products} AS p ON p.product_id = sd.product_id "
            "AND p.is_current "
            f"WHERE sd.business_date > date_sub((SELECT MAX(business_date) FROM {stock}), 90) "
            "GROUP BY sd.store_id, p.category HAVING SUM(sd.units_sold) > 0)))",
            expect_zero(),
            "every store and category that sold in the last 90 days has at least one core SKU",
        ),
        Check(
            "expiry_checks_not_empty",
            f"SELECT COUNT(*) FROM {store_expiry}",
            expect_positive(),
        ),
        Check(
            "expiry_matches_silver",
            f"SELECT ABS((SELECT COUNT(*) FROM {store_expiry}) "
            f"- (SELECT COUNT(*) FROM {silver_checks} AS c "
            f"JOIN {stores} AS s ON s.store_id = c.location_id AND s.is_current "
            f"JOIN {products} AS p ON p.product_id = c.product_id AND p.is_current "
            "WHERE c.location_type = 'STORE')) "
            f"+ ABS((SELECT COALESCE(SUM(units_expiring_7d), 0) FROM {store_expiry}) "
            f"- (SELECT COALESCE(SUM(c.units_expiring_7d), 0) FROM {silver_checks} AS c "
            f"JOIN {stores} AS s ON s.store_id = c.location_id AND s.is_current "
            f"JOIN {products} AS p ON p.product_id = c.product_id AND p.is_current "
            "WHERE c.location_type = 'STORE')) "
            f"+ ABS((SELECT COALESCE(SUM(units_expiring_30d), 0) FROM {store_expiry}) "
            f"- (SELECT COALESCE(SUM(c.units_expiring_30d), 0) FROM {silver_checks} AS c "
            f"JOIN {stores} AS s ON s.store_id = c.location_id AND s.is_current "
            f"JOIN {products} AS p ON p.product_id = c.product_id AND p.is_current "
            "WHERE c.location_type = 'STORE'))",
            expect_zero(),
            "gold store expiry rows and units (7 and 30 days) = silver checks of stores",
        ),
        Check(
            "dc_expiry_matches_silver",
            f"SELECT ABS((SELECT COUNT(*) FROM {dc_expiry}) "
            f"- (SELECT COUNT(*) FROM {silver_checks} AS c "
            f"JOIN {dcs} AS d ON d.dc_id = c.location_id "
            f"JOIN {products} AS p ON p.product_id = c.product_id AND p.is_current "
            "WHERE c.location_type = 'DC')) "
            f"+ ABS((SELECT COALESCE(SUM(units_expiring_30d), 0) FROM {dc_expiry}) "
            f"- (SELECT COALESCE(SUM(c.units_expiring_30d), 0) FROM {silver_checks} AS c "
            f"JOIN {dcs} AS d ON d.dc_id = c.location_id "
            f"JOIN {products} AS p ON p.product_id = c.product_id AND p.is_current "
            "WHERE c.location_type = 'DC'))",
            expect_zero(),
            "gold DC expiry rows and 30-day units = silver checks of DCs",
        ),
        Check(
            "expiry_stock_matches_stock_day",
            f"SELECT ABS((SELECT COALESCE(SUM(stock_units), 0) FROM {store_expiry}) "
            f"- (SELECT COALESCE(SUM(sd.closing_stock), 0) FROM {silver_checks} AS c "
            f"JOIN {stock} AS sd ON sd.store_id = c.location_id AND sd.product_id = c.product_id "
            "AND sd.business_date = c.check_date WHERE c.location_type = 'STORE')) "
            f"+ ABS((SELECT COALESCE(SUM(stock_units), 0) FROM {dc_expiry}) "
            f"- (SELECT COALESCE(SUM(sd.closing_stock), 0) FROM {silver_checks} AS c "
            f"JOIN {dc_stock} AS sd ON sd.dc_id = c.location_id AND sd.product_id = c.product_id "
            "AND sd.business_date = c.check_date WHERE c.location_type = 'DC'))",
            expect_zero(),
            "stock on the check day (stores and DCs) = the stock-day facts on the check dates",
        ),
    ]


def cmd_quality_checks(args, project: Path) -> None:
    from platform_common.identifiers import qualified_name
    from platform_common.job_entrypoint import spark_session
    from platform_common.quality import (
        Check,
        assert_all_passed,
        expect_positive,
        expect_zero,
        format_report,
        run_checks,
    )

    gold = qualified_name(args.catalog, args.gold_schema, "fct_inventory_stock_day")
    on_hand = qualified_name(args.catalog, args.silver_schema, "inventory_stock_on_hand")
    stores = qualified_name(args.catalog, args.gold_schema, "dim_store")
    dcs = qualified_name(args.catalog, args.gold_schema, "dim_dc")
    dc_gold = qualified_name(args.catalog, args.gold_schema, "fct_inventory_dc_stock_day")
    checks = [
        Check("gold_daily_not_empty", f"SELECT COUNT(*) FROM {gold}", expect_positive()),
        Check(
            "latest_stock_matches_source",
            # the gold running sum on the latest day must equal what the source keeps
            f"SELECT COUNT(*) FROM (SELECT h0.* FROM {on_hand} AS h0 JOIN {stores} AS s "
            "ON s.store_id = h0.location_id AND s.is_current AND NOT s.is_virtual) AS h "
            "FULL OUTER JOIN "
            f"(SELECT store_id, product_id, closing_stock FROM {gold} WHERE is_latest) AS g "
            "ON g.store_id = h.location_id AND g.product_id = h.product_id "
            "WHERE g.closing_stock IS DISTINCT FROM h.quantity",
            expect_zero(),
            "gold closing stock on the latest day = source stock_on_hand per store and product",
        ),
        Check(
            "latest_dc_stock_matches_source",
            f"SELECT COUNT(*) FROM (SELECT h0.* FROM {on_hand} AS h0 JOIN {dcs} AS d "
            "ON d.dc_id = h0.location_id) AS h "
            "FULL OUTER JOIN "
            f"(SELECT dc_id, product_id, closing_stock FROM {dc_gold} WHERE is_latest) AS g "
            "ON g.dc_id = h.location_id AND g.product_id = h.product_id "
            "WHERE g.closing_stock IS DISTINCT FROM h.quantity",
            expect_zero(),
            "gold DC closing stock on the latest day = source stock_on_hand per DC and product",
        ),
        *loss_checks(args.catalog, args.silver_schema, args.gold_schema),
        *health_checks(args.catalog, args.silver_schema, args.gold_schema),
    ]
    spark = spark_session()
    results = run_checks(checks, lambda sql: [tuple(row) for row in spark.sql(sql).collect()])
    print(format_report(results))
    assert_all_passed(results)


# Project-specific commands: {"name": function(args, project_dir)}. The shared ones
# (ingest, build-tables, data-quality, publish-metric-views) are always available.
EXTRA = {"quality-checks": cmd_quality_checks}


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    project = _bootstrap(_files_root(argv))
    from platform_common.job_entrypoint import run

    run(PROJECT, project, argv, EXTRA)


if __name__ == "__main__":
    main()
