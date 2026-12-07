"""Job task of the platform_ops bundle: delete old rows from the ops tables.

    python entrypoint.py retention --catalog prod [--ops-schema ops]

Rules: ``projects/platform_ops/src/retention.yml``; logic: ``platform_common.retention``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_REL = Path("projects") / "platform_ops"


def _bootstrap(files_root: str | None) -> Path:
    """Put ``shared/python`` on sys.path; return the project dir."""
    roots = [Path(files_root)] if files_root else []
    if "__file__" in globals():
        roots.append(Path(__file__).resolve().parents[4])  # .../projects/platform_ops/src/jobs
    for root in roots:
        project, shared = root / PROJECT_REL, root / "shared" / "python"
        if (project / "src").is_dir() and (shared / "platform_common").is_dir():
            if str(shared) not in sys.path:
                sys.path.insert(0, str(shared))
            return project
    raise RuntimeError(f"cannot locate project sources under any of {roots}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["retention"])
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--ops-schema", default="ops")
    parser.add_argument("--files-root", help="bundle file path (${workspace.file_path})")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, spark=None) -> dict[str, int]:
    args = parse_args(argv)
    project = _bootstrap(args.files_root)
    from platform_common.retention import apply, load_rules

    if spark is None:
        from pyspark.sql import SparkSession

        spark = SparkSession.builder.getOrCreate()
    rules = load_rules(project / "src" / "retention.yml")
    return apply(spark, args.catalog, args.ops_schema, rules)


if __name__ == "__main__":
    main()
