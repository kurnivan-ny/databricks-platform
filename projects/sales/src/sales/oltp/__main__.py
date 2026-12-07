"""CLI: ``python -m sales.oltp {migrate,seed,tick}``.

The connection string comes from the NEON_DATABASE_URL environment variable (a GitHub
Environment secret) and is never printed.
"""

from __future__ import annotations

import argparse
import os
from datetime import UTC, date, datetime

from sales.generator import GeneratorConfig
from sales.oltp import simulator
from sales.oltp.postgres import PostgresPos

DEFAULT_START = "2025-08-01"  # >= 13 months of history before "now" for YoY and SSSG


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m sales.oltp", description=__doc__.splitlines()[0]
    )
    parser.add_argument("command", choices=["migrate", "seed", "tick"])
    parser.add_argument(
        "--start-date", type=date.fromisoformat, default=date.fromisoformat(DEFAULT_START)
    )
    parser.add_argument(
        "--now",
        type=datetime.fromisoformat,
        default=None,
        help="Simulated current time, naive UTC (default: the real time). For testing.",
    )
    parser.add_argument("--seed", type=int, default=GeneratorConfig().seed)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    url = os.environ.get("NEON_DATABASE_URL")
    if not url:
        raise SystemExit("NEON_DATABASE_URL is not set")
    now = args.now or datetime.now(UTC).replace(tzinfo=None)
    config = GeneratorConfig(seed=args.seed)

    def progress(message: str) -> None:
        print(message, flush=True)

    print(f"{args.command}: connecting to Neon...", flush=True)
    db = PostgresPos.connect(url)
    try:
        if args.command == "migrate":
            summary = simulator.Summary(migrations=simulator.migrate(db))
        elif args.command == "seed":
            summary = simulator.seed(db, args.start_date, now, config, progress)
        else:
            summary = simulator.tick(db, now, config, progress)
    finally:
        db.close()

    print(f"{args.command} at {now:%Y-%m-%d %H:%M} UTC")
    print(f"  migrations applied: {', '.join(summary.migrations) or 'none'}")
    for mutation in summary.mutations:
        detail = f" -> {mutation.unit_price}" if mutation.unit_price is not None else ""
        print(f"  master data: {mutation.kind} {mutation.product_id}{detail}")
    print(
        f"  days synced: {summary.days}; new/changed rows: traffic {summary.traffic_rows}, "
        f"transactions {summary.transactions}, lines {summary.lines}"
    )
    for step, rows in summary.back_office.items():
        print(f"  back office: {step}: {rows} row(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
