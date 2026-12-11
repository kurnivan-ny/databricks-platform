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
