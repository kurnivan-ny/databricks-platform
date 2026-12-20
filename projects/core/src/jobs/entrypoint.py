"""Job entry point of the core bundle (shared commands: platform_common.job_entrypoint).

    python entrypoint.py <command> --catalog dev [options]

Shared commands (ingest, build-tables, data-quality, publish-metric-views) live in
``platform_common.job_entrypoint``. This file only finds the code and adds the commands
that belong to core:

  quality-checks        dimensions not empty, one current row per key, full calendar

The same file runs locally (repo checkout) and in a serverless job, where the bundle
syncs ``projects/core`` and ``shared/python`` under ``${workspace.file_path}``.
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT = "core"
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


def build_checks(catalog: str, gold_schema: str, silver_schema: str = "silver") -> list:
    """Integration checks of the dimensions every domain joins."""
    from platform_common.identifiers import qualified_name
    from platform_common.quality import Check, expect_positive, expect_zero

    gold = lambda t: qualified_name(catalog, gold_schema, t)  # noqa: E731
    silver = lambda t: qualified_name(catalog, silver_schema, t)  # noqa: E731
    checks = []
    for table, key in (("dim_store", "store_id"), ("dim_product", "product_id")):
        checks += [
            Check(f"{table}_not_empty", f"SELECT COUNT(*) FROM {gold(table)}", expect_positive()),
            Check(
                f"{table}_one_current_row_per_key",
                f"SELECT COUNT(*) - COUNT(DISTINCT {key}) FROM {gold(table)} WHERE is_current",
                expect_zero(),
            ),
            Check(
                f"{table}_every_key_has_a_current_row",
                f"SELECT COUNT(DISTINCT {key}) "
                f"- COUNT(DISTINCT CASE WHEN is_current THEN {key} END) FROM {gold(table)}",
                expect_zero(),
            ),
        ]
    checks.append(
        Check(
            "dim_date_covers_2024_to_2027",
            f"SELECT 1461 - COUNT(*) FROM {gold('dim_date')}",
            expect_zero(),
            "one row per day, 2024-01-01 .. 2027-12-31",
        )
    )
    checks += calendar_checks(
        gold("dim_date"), silver("core_fiscal_calendar"), silver("core_holidays")
    )
    return checks


def calendar_checks(dim_date: str, fiscal: str, holidays: str) -> list:
    """Phase 13.1: dim_date carries the source calendars (2025-2027) and nothing invented."""
    from platform_common.quality import Check, expect_zero

    return [
        Check(
            "fiscal_calendar_covers_2025_to_2027_once",
            f"SELECT (SELECT COUNT(*) FROM {fiscal}) - 1095"
            f" + (SELECT COUNT(*) - COUNT(DISTINCT date) FROM {fiscal})"
            f" + (SELECT COUNT(*) FROM {fiscal}"
            " WHERE date < DATE'2025-01-01' OR date > DATE'2027-12-31')",
            expect_zero(),
            "the source has one row per day 2025-01-01 .. 2027-12-31 (1,095 days), no duplicates",
        ),
        Check(
            "dim_date_fiscal_columns_equal_source",
            f"SELECT COUNT(*) FROM {fiscal} AS f LEFT JOIN {dim_date} AS d ON d.date = f.date"
            " WHERE d.date IS NULL OR NOT (d.fiscal_year <=> f.fiscal_year"
            " AND d.fiscal_week <=> f.fiscal_week AND d.fiscal_week_year <=> f.fiscal_week_year"
            " AND d.fiscal_week_start <=> f.fiscal_week_start AND d.period_454 <=> f.period_454"
            " AND d.quarter_454 <=> f.quarter_454 AND d.week_of_period_454 <=> f.week_of_period_454"
            " AND d.fiscal_year_weeks <=> f.fiscal_year_weeks"
            " AND d.comparable_date_ly <=> f.comparable_date_ly)",
            expect_zero(),
            "every source day appears in dim_date with the same fiscal values",
        ),
        Check(
            "every_holiday_date_is_in_dim_date",
            f"SELECT COUNT(*) FROM {holidays} AS h"
            f" LEFT JOIN {dim_date} AS d ON d.date = h.holiday_date"
            " WHERE d.date IS NULL OR d.holiday_codes IS NULL AND h.holiday_type <> 'SCHOOL'",
            expect_zero(),
            "every holiday row lands on a dim_date day (named unless it is a school holiday)",
        ),
        Check(
            "lebaran_aligned_date_has_same_offset",
            f"SELECT COUNT(*) FROM {dim_date} AS a LEFT JOIN {dim_date} AS b"
            " ON b.date = a.lebaran_aligned_date_ly WHERE a.lebaran_aligned_date_ly IS NOT NULL"
            " AND (b.lebaran_day_offset IS NULL OR b.lebaran_day_offset <> a.lebaran_day_offset"
            " OR YEAR(b.date) <> YEAR(a.date) - 1)",
            expect_zero(),
            "last year's aligned date is in the previous year and has the same Lebaran offset",
        ),
        Check(
            "one_lebaran_day_one_per_year",
            f"SELECT (SELECT COUNT(*) FROM (SELECT YEAR(date) AS y FROM {dim_date}"
            " WHERE lebaran_day_offset = 0 GROUP BY YEAR(date) HAVING COUNT(*) <> 1))"
            f" + (SELECT 3 - COUNT(DISTINCT YEAR(date)) FROM {dim_date}"
            " WHERE lebaran_day_offset = 0)",
            expect_zero(),
            "exactly one Idul Fitri day 1 in each of 2025, 2026 and 2027",
        ),
    ]


def cmd_quality_checks(args, project: Path) -> None:
    from platform_common.job_entrypoint import spark_session
    from platform_common.quality import assert_all_passed, format_report, run_checks

    spark = spark_session()
    results = run_checks(
        build_checks(args.catalog, args.gold_schema, args.silver_schema),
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
