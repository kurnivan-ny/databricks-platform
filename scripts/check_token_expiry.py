"""Fail when a Databricks personal access token of the CI user expires soon.

Lists the tokens of the authenticated user (``GET /api/2.0/token/list``; only metadata,
never token values) and exits 1 when any token expires within ``--days`` days, so the
scheduled GitHub workflow fails and GitHub emails the repository owner.

Usage: python scripts/check_token_expiry.py [--days 14]
Auth: DATABRICKS_HOST + DATABRICKS_TOKEN (CI) or a CLI profile, via the Databricks CLI.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Iterable, Mapping
from typing import Any

from verify_dashboards import cli

NEVER = -1


def days_left(token: Mapping[str, Any], now: float) -> float | None:
    expiry = int(token.get("expiry_time", NEVER))
    if expiry in (NEVER, 0):
        return None
    return (expiry / 1000 - now) / 86400


def report(
    tokens: Iterable[Mapping[str, Any]], warn_days: int, now: float
) -> tuple[list[str], int]:
    lines, expiring = [], 0
    tokens = sorted(tokens, key=lambda t: (days_left(t, now) is None, days_left(t, now) or 0))
    for token in tokens:
        name = token.get("comment") or f"token {str(token.get('token_id', '?'))[:8]}"
        left = days_left(token, now)
        if left is None:
            lines.append(f"[OK]   {name}: never expires")
            continue
        due = time.strftime("%Y-%m-%d", time.gmtime(int(token["expiry_time"]) / 1000))
        if left < warn_days:
            expiring += 1
            state = "EXPIRED" if left < 0 else "ROTATE"
            lines.append(f"[{state}] {name}: expires {due} ({left:.0f} days)")
        else:
            lines.append(f"[OK]   {name}: expires {due} ({left:.0f} days)")
    return lines, expiring


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=int, default=14, help="warn this many days ahead")
    args = parser.parse_args(argv)

    response = cli("tokens", "list")
    tokens = response if isinstance(response, list) else response.get("token_infos", [])
    lines, expiring = report(tokens, args.days, time.time())
    print("\n".join(lines) or "no tokens found")
    if expiring:
        print(f"{expiring} token(s) expire within {args.days} days: see docs/secrets.md#6-rotation")
    return 1 if expiring else 0


if __name__ == "__main__":
    sys.exit(main())
