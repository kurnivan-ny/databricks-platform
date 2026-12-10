"""Generate business dashboards from their specs, or check that they are up to date.

Every ``projects/<p>/dashboards/<name>.spec.yml`` produces ``<name>.lvdash.json`` next to
it (the tokenised template that ``render_dashboards.py`` renders per target). The design
(theme, KPI cards, charts, filters) lives once in ``platform_common.dashboards``.

Usage
  python scripts/build_dashboards.py generate [--project sales]   write the JSON
  python scripts/build_dashboards.py check    [--project sales]   fail if a JSON is stale
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared" / "python"))

from platform_common.dashboards import build_file  # noqa: E402

SPEC_SUFFIX, JSON_SUFFIX = ".spec.yml", ".lvdash.json"


def specs(root: Path = ROOT, project: str | None = None) -> list[Path]:
    pattern = f"projects/{project or '*'}/dashboards/*{SPEC_SUFFIX}"
    return sorted(root.glob(pattern))


def output_path(spec: Path) -> Path:
    return spec.with_name(spec.name[: -len(SPEC_SUFFIX)] + JSON_SUFFIX)


def to_text(board: dict[str, Any]) -> str:
    return json.dumps(board, indent=2, ensure_ascii=False) + "\n"


def stale(spec: Path) -> bool:
    """True when the committed JSON is not what the spec generates (parsed comparison)."""
    target = output_path(spec)
    if not target.exists():
        return True
    return json.loads(target.read_text(encoding="utf-8")) != build_file(spec)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["generate", "check"])
    parser.add_argument("--project", help="only this project (default: all)")
    args = parser.parse_args(argv)

    found = specs(project=args.project)
    if not found:
        print("no dashboard specs found", file=sys.stderr)
        return 1
    if args.command == "generate":
        for spec in found:
            target = output_path(spec)
            target.write_text(to_text(build_file(spec)), encoding="utf-8", newline="\n")
            print(f"wrote {target.relative_to(ROOT)}")
        return 0
    outdated = [spec for spec in found if stale(spec)]
    for spec in outdated:
        print(
            f"{output_path(spec).relative_to(ROOT)} is out of date: run "
            "python scripts/build_dashboards.py generate",
            file=sys.stderr,
        )
    if not outdated:
        print(f"{len(found)} dashboard(s) up to date")
    return 1 if outdated else 0


if __name__ == "__main__":
    sys.exit(main())
