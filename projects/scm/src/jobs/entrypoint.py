"""Job entry point of the scm bundle (shared commands: platform_common.job_entrypoint).

    python entrypoint.py <command> --catalog dev [options]

Shared commands (ingest, build-tables, data-quality, publish-metric-views) live in
``platform_common.job_entrypoint``. This file only finds the code and adds the commands
that belong to scm:

  quality-checks        reconcile every gold fact with its silver source tables

The same file runs locally (repo checkout) and in a serverless job, where the bundle
syncs ``projects/scm`` and ``shared/python`` under ``${workspace.file_path}``.
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT = "scm"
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


def build_checks(catalog: str, silver: str, gold: str) -> list:
    """The reconciliation checks: gold facts are not empty and add up to silver."""
    from platform_common.identifiers import qualified_name
    from platform_common.quality import Check, expect_positive, expect_zero

    def s(table: str) -> str:
        return qualified_name(catalog, silver, table)

    def g(table: str) -> str:
        return qualified_name(catalog, gold, table)

    checks = [
        Check(f"{table}_not_empty", f"SELECT COUNT(*) FROM {g(table)}", expect_positive())
        for table in (
            "fct_scm_outbound_day",
            "fct_scm_inbound_day",
            "fct_scm_journey_step_day",
            "fct_scm_fulfillment_day",
            "fct_scm_productivity_day",
            "fct_scm_order_cycle",
            "fct_scm_dc_capacity_day",
            "fct_scm_truck_trip_day",
            "fct_scm_replenishment_week",
            "fct_scm_online_cost_month",
        )
    ]
    checks += [
        Check(
            "outbound_orders_and_units_match_silver",
            f"SELECT ABS((SELECT SUM(do_count) FROM {g('fct_scm_outbound_day')}) "
            f"- (SELECT COUNT(*) FROM {s('scm_delivery_orders')} AS d "
            f"JOIN {s('scm_store_orders')} AS o ON o.sto_id = d.sto_id)) "
            f"+ ABS((SELECT SUM(shipped_qty) FROM {g('fct_scm_outbound_day')}) "
            f"- (SELECT COALESCE(SUM(l.shipped_qty), 0) FROM {s('scm_do_lines')} AS l "
            f"JOIN {s('scm_delivery_orders')} AS d ON d.do_id = l.do_id "
            f"JOIN {s('scm_store_orders')} AS o ON o.sto_id = d.sto_id))",
            expect_zero(),
            "gold delivery orders and shipped units = silver (no order lost or counted twice)",
        ),
        Check(
            "inbound_lines_and_units_match_silver",
            f"SELECT ABS((SELECT SUM(po_lines) FROM {g('fct_scm_inbound_day')}) "
            f"- (SELECT COUNT(*) FROM {s('scm_po_lines')} AS l "
            f"JOIN {s('scm_purchase_orders')} AS p ON p.po_id = l.po_id)) "
            f"+ ABS((SELECT SUM(po_qty) FROM {g('fct_scm_inbound_day')}) "
            f"- (SELECT COALESCE(SUM(l.po_qty), 0) FROM {s('scm_po_lines')} AS l "
            f"JOIN {s('scm_purchase_orders')} AS p ON p.po_id = l.po_id))",
            expect_zero(),
            "gold PO lines and ordered units = silver",
        ),
        Check(
            "online_orders_match_silver",
            f"SELECT ABS((SELECT SUM(online_orders) FROM {g('fct_scm_fulfillment_day')}) "
            f"- (SELECT COUNT(*) FROM {s('scm_fulfillment_orders')}))",
            expect_zero(),
            "gold online orders = silver fulfilment rows",
        ),
        Check(
            "labour_units_and_cost_match_silver",
            f"SELECT ABS((SELECT SUM(output_qty) FROM {g('fct_scm_productivity_day')}) "
            f"- (SELECT COALESCE(SUM(output_qty), 0) FROM {s('scm_manpower_shifts')})) "
            f"+ ABS((SELECT SUM(manpower_cost) FROM {g('fct_scm_productivity_day')}) "
            f"- (SELECT COALESCE(SUM(cost), 0) FROM {s('scm_manpower_shifts')}))",
            expect_zero(),
            "gold units processed and labour cost = silver",
        ),
        Check(
            "journey_events_match_silver",
            f"SELECT ABS((SELECT SUM(step_events) FROM {g('fct_scm_journey_step_day')}) "
            f"- (SELECT COUNT(*) FROM {s('scm_inbound_events')} AS e "
            f"JOIN {s('scm_purchase_orders')} AS p ON p.po_id = e.po_id) "
            f"- (SELECT COUNT(*) FROM {s('scm_outbound_events')} AS e "
            f"JOIN {s('scm_delivery_orders')} AS d ON d.do_id = e.do_id "
            f"JOIN {s('scm_store_orders')} AS o ON o.sto_id = d.sto_id))",
            expect_zero(),
            "gold step events = silver inbound and outbound events",
        ),
        Check(
            "order_cycle_orders_match_silver",
            f"SELECT ABS((SELECT COUNT(*) FROM {g('fct_scm_order_cycle')} "
            f"WHERE process = 'INBOUND') "
            f"- (SELECT COUNT(DISTINCT p.po_id) FROM {s('scm_purchase_orders')} AS p "
            f"JOIN {s('scm_inbound_events')} AS e ON e.po_id = p.po_id)) "
            f"+ ABS((SELECT COUNT(*) FROM {g('fct_scm_order_cycle')} WHERE process = 'OUTBOUND') "
            f"- (SELECT COUNT(DISTINCT d.do_id) FROM {s('scm_delivery_orders')} AS d "
            f"JOIN {s('scm_store_orders')} AS o ON o.sto_id = d.sto_id "
            f"JOIN {s('scm_outbound_events')} AS e ON e.do_id = d.do_id))",
            expect_zero(),
            "gold order-cycle rows = silver purchase and delivery orders that have step events",
        ),
        Check(
            "order_cycle_hours_match_silver_events",
            f"SELECT ROUND(ABS(COALESCE((SELECT SUM(cycle_hours) FROM {g('fct_scm_order_cycle')} "
            f"WHERE process = 'INBOUND'), 0) "
            f"- COALESCE((SELECT SUM(timestampdiff(SECOND, t1, t8) / 3600.0) "
            f"FROM (SELECT po_id, MAX(CASE WHEN step = 1 THEN event_ts END) AS t1, "
            f"MAX(CASE WHEN step = 8 THEN event_ts END) AS t8 FROM {s('scm_inbound_events')} "
            f"GROUP BY po_id) WHERE t8 IS NOT NULL), 0)), 3)",
            expect_zero(),
            "total inbound cycle hours in gold = last minus first step time from silver events",
        ),
        Check(
            "truck_trips_match_silver",
            f"SELECT ABS((SELECT SUM(trips) FROM {g('fct_scm_truck_trip_day')}) "
            f"- (SELECT COUNT(*) FROM {s('scm_truck_trips')})) "
            f"+ ABS((SELECT SUM(loaded_units) FROM {g('fct_scm_truck_trip_day')}) "
            f"- (SELECT COALESCE(SUM(loaded_units), 0) FROM {s('scm_truck_trips')})) "
            f"+ ABS((SELECT SUM(stops) FROM {g('fct_scm_truck_trip_day')}) "
            f"- (SELECT COALESCE(SUM(stops), 0) FROM {s('scm_truck_trips')})) "
            f"+ ROUND(ABS((SELECT SUM(distance_km) FROM {g('fct_scm_truck_trip_day')}) "
            f"- (SELECT COALESCE(SUM(distance_km), 0) FROM {s('scm_truck_trips')})), 3)",
            expect_zero(),
            "gold truck trips, loaded units, stops and km = silver trips",
        ),
        Check(
            "truck_stops_match_trip_loads",
            f"SELECT COUNT(*) FROM {s('scm_truck_trips')} AS t "
            f"LEFT JOIN (SELECT trip_id, COUNT(*) AS stop_rows, SUM(units_loaded) AS stop_units "
            f"FROM {s('scm_truck_trip_stops')} GROUP BY trip_id) AS x ON x.trip_id = t.trip_id "
            f"WHERE COALESCE(x.stop_units, 0) <> t.loaded_units "
            f"OR COALESCE(x.stop_rows, 0) <> t.stops",
            expect_zero(),
            "every trip: units and count of its stops = the trip's loaded units and stops",
        ),
        Check(
            "truck_fill_rate_is_load_over_capacity",
            f"SELECT COUNT(*) FROM {s('scm_truck_trips')} "
            f"WHERE fill_rate > 1 OR fill_rate <= 0 OR loaded_units > capacity_units "
            f"OR loaded_m3 > capacity_m3 "
            f"OR ABS(fill_rate - loaded_units / capacity_units) > 0.001",
            expect_zero(),
            "fill rate = loaded / capacity units, in (0, 1], loads within capacity (units and m3)",
        ),
        Check(
            "dc_capacity_units_match_silver",
            f"SELECT ABS((SELECT SUM(units_handled) FROM {g('fct_scm_dc_capacity_day')}) "
            f"- (SELECT COALESCE(SUM(m.output_qty), 0) FROM {s('scm_manpower_shifts')} AS m "
            f"JOIN {s('scm_dc_capacity')} AS c ON c.dc_id = m.dc_id "
            f"AND c.capacity_month = CAST(date_trunc('MONTH', m.work_date) AS DATE)))",
            expect_zero(),
            "gold units handled = silver labour units on days whose month has a capacity row",
        ),
        Check(
            "dc_capacity_covers_labour_days",
            f"SELECT COUNT(DISTINCT m.dc_id, m.work_date) FROM {s('scm_manpower_shifts')} AS m "
            f"LEFT JOIN {s('scm_dc_capacity')} AS c ON c.dc_id = m.dc_id "
            f"AND c.capacity_month = CAST(date_trunc('MONTH', m.work_date) AS DATE) "
            f"WHERE c.dc_id IS NULL",
            expect_zero(),
            "every DC working day has a capacity row for its month (none left out of utilisation)",
        ),
        Check(
            "replenishment_units_match_silver",
            f"SELECT ABS((SELECT SUM(shipped_units) FROM {g('fct_scm_replenishment_week')}) "
            f"- (SELECT COALESCE(SUM(l.shipped_qty), 0) FROM {s('scm_do_lines')} AS l "
            f"JOIN {s('scm_delivery_orders')} AS d ON d.do_id = l.do_id "
            f"JOIN {s('scm_store_orders')} AS o ON o.sto_id = d.sto_id "
            f"WHERE o.reason = 'REPLENISH' AND d.gi_at IS NOT NULL))",
            expect_zero(),
            "gold replenishment units = silver shipped units of replenishment orders issued",
        ),
        Check(
            "online_cost_orders_match_silver",
            f"SELECT ABS((SELECT SUM(online_orders) FROM {g('fct_scm_online_cost_month')}) "
            f"- (SELECT COUNT(*) FROM {s('scm_fulfillment_orders')} AS f "
            f"WHERE f.fulfilled_from IN (SELECT dc_id FROM {g('dim_dc')})))",
            expect_zero(),
            "gold DC-fulfilled online orders = silver fulfilment rows of a DC",
        ),
    ]
    return checks


def cmd_quality_checks(args, project: Path) -> None:
    from platform_common.job_entrypoint import spark_session
    from platform_common.quality import assert_all_passed, format_report, run_checks

    spark = spark_session()
    results = run_checks(
        build_checks(args.catalog, args.silver_schema, args.gold_schema),
        lambda sql: [tuple(row) for row in spark.sql(sql).collect()],
    )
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
