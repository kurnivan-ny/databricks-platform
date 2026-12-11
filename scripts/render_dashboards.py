"""Render dashboard and Genie space templates per bundle target, or capture a dashboard back.

Metric-view datasets in AI/BI dashboards need fully qualified names, which bundle
variables cannot reach inside the .lvdash.json file. Templates in
``projects/<p>/dashboards/`` therefore use tokens, rendered into the git-ignored
``projects/<p>/.build/dashboards/`` that the bundle deploys:

    __CATALOG__      -> the target's ``catalog`` variable
    __GOLD_SCHEMA__      -> the target's ``gold_schema`` variable (tables in SQL datasets)
    __SEMANTIC_SCHEMA__  -> the target's ``semantic_schema`` variable (metric views)

A bundle may leave out a variable whose token its templates do not use (platform_ops
reads its tables by bare name); a template that uses it then fails as unrendered.

A Genie space refuses to save when one of its metric views does not exist yet, and a new
metric view only appears when the job runs after the deploy. So render leaves out (with a
warning) every Genie data source, and the example SQL that reads it, that is not yet in the
target's semantic schema; the next deploy after the job run adds it. If the lookup fails,
everything is kept.

Usage
  python scripts/render_dashboards.py render  --project-dir projects/sales --target dev
  python scripts/render_dashboards.py capture --project-dir projects/sales --target dev
      (after ``databricks bundle generate dashboard --resource <key> --force`` wrote the
       edited dashboard into .build/, turn it back into a tokenised template)
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

TOKENS = {
    "__CATALOG__": "catalog",
    "__GOLD_SCHEMA__": "gold_schema",
    "__SEMANTIC_SCHEMA__": "semantic_schema",
}
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
TEMPLATE_DIR, BUILD_DIR = "dashboards", Path(".build") / "dashboards"
PATTERN = "*.lvdash.json"
# Genie spaces use the same tokens (metric views as data sources); render-only, no capture.
GENIE_DIR, GENIE_BUILD_DIR, GENIE_PATTERN = "genie", Path(".build") / "genie", "*.geniespace.json"


def target_values(bundle: dict[str, Any], target: str) -> dict[str, str]:
    """Resolve the variables used by the tokens: defaults, then target overrides.
    Variables the bundle does not define are skipped (their tokens stay unrendered)."""
    targets = bundle.get("targets") or {}
    if target not in targets:
        raise SystemExit(f"target {target!r} not found (available: {sorted(targets)})")
    values: dict[str, Any] = {}
    for name, spec in (bundle.get("variables") or {}).items():
        if isinstance(spec, dict) and "default" in spec:
            values[name] = spec["default"]
    values.update((targets[target] or {}).get("variables") or {})
    resolved = {}
    for token, variable in TOKENS.items():
        if variable not in values:
            continue
        value = values[variable]
        if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
            raise SystemExit(f"variable {variable!r} for target {target!r} must be an identifier")
        resolved[token] = value
    return resolved


def render_text(text: str, values: dict[str, str]) -> str:
    for token, value in values.items():
        text = text.replace(token, value)
    leftover = [t for t in TOKENS if t in text]
    if leftover:
        raise ValueError(f"unrendered tokens: {leftover}")
    return text


def capture(dashboard: dict[str, Any], values: dict[str, str]) -> dict[str, Any]:
    """Replace this target's catalog.schema prefixes with tokens in dataset references."""
    if "__CATALOG__" not in values:
        return dashboard  # this bundle's templates use no tokens
    prefixes = [
        (f"{values['__CATALOG__']}.{values[schema]}.", f"__CATALOG__.{schema}.")
        for schema in ("__SEMANTIC_SCHEMA__", "__GOLD_SCHEMA__")
        if schema in values
    ]
    for dataset in dashboard.get("datasets", []):
        for concrete, tokenised in prefixes:
            asset = dataset.get("asset_name")
            if isinstance(asset, str) and asset.startswith(concrete):
                dataset["asset_name"] = tokenised + asset[len(concrete) :]
            if "queryLines" in dataset:
                dataset["queryLines"] = [
                    line.replace(concrete, tokenised) for line in dataset["queryLines"]
                ]
    return dashboard


def existing_views(catalog: str, schema: str) -> set[str] | None:
    """Names of the tables and views in catalog.schema, or None when the lookup fails."""
    try:
        out = subprocess.run(
            ["databricks", "tables", "list", catalog, schema, "-o", "json"],
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        ).stdout
        return {t["name"] for t in json.loads(out or "[]")}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None


def prune_genie_sources(
    space: dict[str, Any], prefix: str, existing: set[str] | None
) -> tuple[dict[str, Any], list[str]]:
    """Drop data sources under ``prefix`` that do not exist, and examples that read them."""
    if existing is None:
        return space, []
    tables = space.get("data_sources", {}).get("tables", [])
    missing = [
        t["identifier"]
        for t in tables
        if t["identifier"].startswith(prefix)
        and t["identifier"].removeprefix(prefix) not in existing
    ]
    if not missing:
        return space, []
    space["data_sources"]["tables"] = [t for t in tables if t["identifier"] not in missing]
    examples = space.get("instructions", {}).get("example_question_sqls")
    if examples is not None:
        space["instructions"]["example_question_sqls"] = [
            e for e in examples if not any(m in "".join(e.get("sql", [])) for m in missing)
        ]
    return space, missing


def load_bundle(project_dir: Path) -> dict[str, Any]:
    import yaml

    return yaml.safe_load((project_dir / "databricks.yml").read_text(encoding="utf-8")) or {}


def cmd_render(
    project_dir: Path,
    target: str,
    lookup: Callable[[str, str], set[str] | None] = existing_views,
) -> list[Path]:
    values = target_values(load_bundle(project_dir), target)
    written = []
    for source, build, pattern in (
        (TEMPLATE_DIR, BUILD_DIR, PATTERN),
        (GENIE_DIR, GENIE_BUILD_DIR, GENIE_PATTERN),
    ):
        for template in sorted((project_dir / source).glob(pattern)):
            rendered = render_text(template.read_text(encoding="utf-8"), values)
            data = json.loads(rendered)  # fail fast on invalid JSON
            if source == GENIE_DIR and "__SEMANTIC_SCHEMA__" in values:
                catalog, schema = values["__CATALOG__"], values["__SEMANTIC_SCHEMA__"]
                data, missing = prune_genie_sources(
                    data, f"{catalog}.{schema}.", lookup(catalog, schema)
                )
                if missing:
                    print(
                        f"warning: {template.name}: not yet in {catalog}.{schema}, left out "
                        f"until the next deploy: {', '.join(missing)}",
                        file=sys.stderr,
                    )
                    rendered = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
            out_dir = project_dir / build
            out_dir.mkdir(parents=True, exist_ok=True)
            out = out_dir / template.name
            out.write_text(rendered, encoding="utf-8", newline="\n")
            written.append(out)
    return written


def cmd_capture(project_dir: Path, target: str) -> list[Path]:
    values = target_values(load_bundle(project_dir), target)
    written = []
    for built in sorted((project_dir / BUILD_DIR).glob(PATTERN)):
        data = capture(json.loads(built.read_text(encoding="utf-8")), values)
        out = project_dir / TEMPLATE_DIR / built.name
        out.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
        )
        written.append(out)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["render", "capture"])
    parser.add_argument("--project-dir", required=True, type=Path)
    parser.add_argument("--target", required=True)
    args = parser.parse_args(argv)
    handler = cmd_render if args.command == "render" else cmd_capture
    for path in handler(args.project_dir, args.target):
        print(f"{args.command}: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
