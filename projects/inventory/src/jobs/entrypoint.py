"""Job entry point of the inventory bundle (shared commands: platform_common.job_entrypoint).

    python entrypoint.py <command> --catalog dev [options]

Shared commands (ingest, build-tables, data-quality, publish-metric-views) live in
``platform_common.job_entrypoint``. This file only finds the code and adds the commands
that belong to inventory:

  quality-checks        reconcile gold closing stock (stores, DCs) with the source's stock on hand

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
