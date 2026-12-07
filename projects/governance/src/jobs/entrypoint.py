"""Job task of the governance bundle: apply (or remove) ABAC on one catalog.

    python entrypoint.py --catalog prod --enforce true [--schema governance]

See ``platform_common.governance`` for what is created and in which order.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _bootstrap(files_root: str | None) -> None:
    """Put ``shared/python`` on sys.path (workspace files root or the repo checkout)."""
    roots = [Path(files_root)] if files_root else []
    if "__file__" in globals():
        roots.append(Path(__file__).resolve().parents[4])  # .../projects/governance/src/jobs
    for root in roots:
        shared = root / "shared" / "python"
        if (shared / "platform_common").is_dir():
            if str(shared) not in sys.path:
                sys.path.insert(0, str(shared))
            return
    raise RuntimeError(f"cannot locate shared/python under any of {roots}")


def _flag(value: str) -> bool:
    if value.lower() not in ("true", "false"):
        raise argparse.ArgumentTypeError(f"expected true or false, got {value!r}")
    return value.lower() == "true"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--schema", default="governance")
    parser.add_argument("--viewer-schemas", default="gold", help="comma-separated")
    parser.add_argument("--enforce", type=_flag, required=True)
    parser.add_argument("--files-root", help="bundle file path (${workspace.file_path})")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, spark=None) -> list[str]:
    args = parse_args(argv)
    _bootstrap(args.files_root)
    from platform_common.governance import Settings, apply

    if spark is None:
        from pyspark.sql import SparkSession

        spark = SparkSession.builder.getOrCreate()
    settings = Settings(
        catalog=args.catalog,
        schema=args.schema,
        viewer_schemas=tuple(s.strip() for s in args.viewer_schemas.split(",") if s.strip()),
    )
    return apply(spark, settings, args.enforce)


if __name__ == "__main__":
    main()
