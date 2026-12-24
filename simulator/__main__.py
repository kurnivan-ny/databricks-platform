"""CLI: ``python -m simulator {migrate,seed,tick,size,reseed}``.

The connection string comes from the NEON_DATABASE_URL environment variable (a GitHub
Environment secret, or a local test URL) and is never printed.
"""

from __future__ import annotations

import argparse
import os
import time
from datetime import UTC, date, datetime

from simulator import engine
from simulator.config import START_DATE
from simulator.db import Postgres


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m simulator", description=__doc__.splitlines()[0]
    )
    parser.add_argument("command", choices=["migrate", "seed", "tick", "size", "reseed"])
    parser.add_argument("--start-date", type=date.fromisoformat, default=START_DATE)
    parser.add_argument(
        "--now",
        type=datetime.fromisoformat,
        default=None,
        help="Simulated current time, naive UTC (default: the real time). For testing.",
    )
    parser.add_argument(
        "--database",
        help="reseed: name of the database to wipe; must equal the one in NEON_DATABASE_URL.",
    )
    parser.add_argument("--yes-i-mean-it", action="store_true", help="reseed: confirm the wipe.")
    parser.add_argument(
        "--max-full-mb", type=float, help="size: fail if the extrapolation is larger."
    )
    parser.add_argument("--days", type=int, default=60, help="size: days simulated so far.")
    parser.add_argument(
        "--full-days", type=int, default=710, help="size: days of the full history."
    )
    parser.add_argument(
        "--vacuum",
        action="store_true",
        help="size: VACUUM (FULL, ANALYZE) first, so only live data is measured (CI only: it"
        " locks every table; never use it on Neon).",
    )
    return parser.parse_args(argv)


def print_size(db: Postgres) -> None:
    total, report = db.size_report()
    print(f"database size: {total / 1024 / 1024:.1f} MB")
    print(f"{'table':<32}{'rows':>10}{'MB':>10}")
    for name, rows, size in sorted(report, key=lambda r: -r[2]):
        print(f"{name:<32}{rows:>10}{size / 1024 / 1024:>10.2f}")


def check_size(db: Postgres, args: argparse.Namespace) -> int:
    """Size gate: the fixed part (master data) is small, so extrapolate linearly from the days run."""  # noqa: E501
    if args.max_full_mb is None:
        return 0
    total_mb = db.size_report()[0] / 1024 / 1024
    base_mb = db.empty_size_mb()
    full = base_mb + (total_mb - base_mb) * args.full_days / args.days
    print(
        f"extrapolated size of {args.full_days} days: {full:.0f} MB (limit {args.max_full_mb:.0f})"
    )
    return 0 if full <= args.max_full_mb else 1


def reseed(db: Postgres, args: argparse.Namespace) -> int:
    """Drop every simulator schema and the migration log; the next ``seed`` starts clean."""
    current = db.query("SELECT current_database()")[0][0]
    if not args.yes_i_mean_it or args.database != current:
        raise SystemExit(
            f"reseed wipes database '{current}': pass --database {current} --yes-i-mean-it"
        )
    db.drop_all()
    print(f"reseed: simulator schemas dropped in '{current}'; run migrate and seed next")
    return 0


def error_summary(error: Exception) -> str:
    """Kind of error and the table it hit. Leaves out the message: it can hold the host name,
    and annotations of a public repository are visible to everyone."""
    diag = getattr(error, "diag", None)
    table = ".".join(filter(None, (getattr(diag, k, None) for k in ("schema_name", "table_name"))))
    details = [getattr(error, "sqlstate", None), table, getattr(diag, "constraint_name", None)]
    return " ".join([type(error).__name__, *filter(None, details)])


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    url = os.environ.get("NEON_DATABASE_URL")
    if not url:
        raise SystemExit("NEON_DATABASE_URL is not set")
    now = args.now or datetime.now(UTC).replace(tzinfo=None)

    def progress(message: str) -> None:
        print(message, flush=True)

    print(f"{args.command}: connecting...", flush=True)
    db = Postgres.connect(url)
    started = time.monotonic()
    try:
        if args.command == "size":
            if args.vacuum:
                # dead rows from seed updates and catalog bloat from the tests would otherwise
                # make the size depend on when autovacuum happened to run
                db.conn.execute("VACUUM (FULL, ANALYZE)")
            print_size(db)
            return check_size(db, args)
        if args.command == "reseed":
            return reseed(db, args)
        if args.command == "migrate":
            summary = engine.Summary(migrations=engine.migrate(db))
        elif args.command == "seed":
            summary = engine.seed(db, args.start_date, now, progress)
        else:
            summary = engine.tick(db, now, progress)
    finally:
        db.close()

    print(f"{args.command} at {now:%Y-%m-%d %H:%M} UTC ({time.monotonic() - started:.0f} s)")
    print(f"  migrations applied: {', '.join(summary.migrations) or 'none'}")
    print(f"  days simulated: {summary.days}")
    for table, rows in sorted(summary.rows.items()):
        print(f"  {table}: {rows} row(s) new or changed")
    return 0


if __name__ == "__main__":
    try:
        code = main()
    except Exception as error:
        print(f"::error title=Simulator failed::{error_summary(error)}", flush=True)
        raise
    raise SystemExit(code)
