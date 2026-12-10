"""Render and publish Unity Catalog metric views kept as YAML files in a project.

Metric views are not a Databricks Asset Bundle resource type, so each project stores its
definitions under ``src/metric_views/<view_name>.yaml`` and a job task publishes them with
``CREATE OR REPLACE VIEW ... WITH METRICS LANGUAGE YAML``. Redeploying an older git ref
and re-running the job therefore also rolls metric views back.

YAML files may contain ``${name}`` placeholders (e.g. ``${catalog}``). Only placeholders
are substituted, and every substituted value must be a plain identifier.

Last year and year-on-year measures are generated, so each KPI is written once. A measure
may declare ``compare``:

  py        adds ``<name>_py`` (last year)
  yoy       adds ``<name>_py`` and ``<name>_yoy``     = MEASURE(x) / NULLIF(MEASURE(x_py), 0) - 1
  yoy_pts   adds ``<name>_py`` and ``<name>_yoy_pts`` = MEASURE(x) - MEASURE(x_py)  (rates)

``<name>_py`` is derived from ``expr``: ``SUM(col)`` (or COUNT, AVG, MIN, MAX of one
column) becomes ``SUM(col_py)``, and an expression made of ``MEASURE(m)`` references
becomes the same expression over ``MEASURE(m_py)``. Anything else needs ``py_expr``. The
generated measures follow their base measure, so references stay defined before use.
Every helper here (``measure_names``, ``validate_spec``, ``load_definitions``) sees the
expanded view.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from platform_common.identifiers import qualified_name, validate_identifier
from platform_common.templating import render

_MEASURE_REF = re.compile(r"MEASURE\(\s*`?([A-Za-z_][A-Za-z0-9_]*)`?\s*\)", re.IGNORECASE)
_SIMPLE_AGG = re.compile(
    r"^\s*(SUM|COUNT|AVG|MIN|MAX)\(\s*`?([A-Za-z_][A-Za-z0-9_]*)`?\s*\)\s*$", re.IGNORECASE
)
_MEASURE_ONLY = re.compile(r"MEASURE\([^()]*\)|NULLIF|[\s0-9.+\-*/(),]", re.IGNORECASE)
_TRAILING_NOTE = re.compile(r"^(.*?)\s*(\([^()]*\))$")
SUPPORTED_VERSIONS = {"0.1", "1.1"}
COMPARE_MODES = ("py", "yoy", "yoy_pts")
GENERATOR_KEYS = ("compare", "py_expr")


@dataclass(frozen=True)
class MetricViewDefinition:
    name: str
    yaml_text: str


def load_definitions(directory: str | Path) -> list[MetricViewDefinition]:
    """Load ``*.yaml`` files; the file stem is the view name. Files that use ``compare``
    are returned expanded (generated ``_py`` / ``_yoy`` measures included)."""
    paths = sorted(Path(directory).glob("*.yaml"))
    definitions = []
    for path in paths:
        name = validate_identifier(path.stem)
        definitions.append(
            MetricViewDefinition(name, expand_yaml(path.read_text(encoding="utf-8")))
        )
    return definitions


def expand_yaml(text: str) -> str:
    """Return the YAML with generated measures; unchanged when nothing is generated."""
    if not any(f"{key}:" in text for key in GENERATOR_KEYS):
        return text
    import yaml  # PyYAML: preinstalled on Databricks runtimes, in requirements-dev locally

    spec = yaml.safe_load(text) or {}
    if not any(_is_generator(item) for item in spec.get("measures") or []):
        return text
    spec = dict(spec, measures=expand_measures(spec["measures"]))
    if spec.get("joins"):
        spec["joins"] = _join_keys(spec["joins"])
    return yaml.safe_dump(spec, sort_keys=False, allow_unicode=True, width=1000)


def _join_keys(joins: list[object]) -> list[object]:
    """YAML 1.1 reads an unquoted ``on:`` key as the boolean True; dumped back it would
    become ``true:``, which metric views reject. Restore it (nested joins included)."""
    fixed: list[object] = []
    for join in joins:
        if isinstance(join, Mapping):
            join = {("on" if key is True else key): value for key, value in join.items()}
            if join.get("joins"):
                join["joins"] = _join_keys(join["joins"])
        fixed.append(join)
    return fixed


def _is_generator(item: object) -> bool:
    return isinstance(item, Mapping) and any(key in item for key in GENERATOR_KEYS)


def _label(item: Mapping[str, object], suffix: str) -> str:
    """``Selling area (m2 x months)`` + ``LY`` -> ``Selling area LY (m2 x months)``."""
    text = str(item.get("display_name") or item.get("name"))
    match = _TRAILING_NOTE.match(text)
    return f"{match.group(1)} {suffix} {match.group(2)}" if match else f"{text} {suffix}"


def prior_year_expr(item: Mapping[str, object], available: set[str]) -> str:
    """The last-year expression of a measure (see the module docstring)."""
    name, expr = str(item.get("name")), str(item.get("expr") or "")
    if item.get("py_expr"):
        return str(item["py_expr"])
    aggregate = _SIMPLE_AGG.match(expr)
    if aggregate:
        return f"{aggregate.group(1)}({aggregate.group(2)}_py)"
    refs = _MEASURE_REF.findall(expr)
    if refs and not _MEASURE_ONLY.sub("", expr).strip():
        missing = [ref for ref in refs if f"{ref}_py" not in available]
        if missing:
            raise ValueError(
                f"measure {name!r}: no last-year measure for {missing}; add compare to "
                "them or give py_expr"
            )
        return _MEASURE_REF.sub(lambda m: f"MEASURE({m.group(1)}_py)", expr)
    raise ValueError(f"measure {name!r}: cannot derive last year from {expr!r}; give py_expr")


def expand_measures(items: list[Mapping[str, object]]) -> list[dict[str, object]]:
    """Expand ``compare`` / ``py_expr`` into explicit measures, each after its base."""
    expanded: list[dict[str, object]] = []
    available: set[str] = set()
    for item in items:
        if not _is_generator(item):
            expanded.append(dict(item))
            available.add(str(item.get("name")))
            continue
        name = str(item.get("name"))
        mode = item.get("compare", "py")
        if mode not in COMPARE_MODES:
            raise ValueError(f"measure {name!r}: compare must be one of {list(COMPARE_MODES)}")
        expanded.append({k: v for k, v in item.items() if k not in GENERATOR_KEYS})
        py = f"{name}_py"
        expanded.append(
            {
                "name": py,
                "expr": prior_year_expr(item, available),
                "display_name": _label(item, "LY"),
            }
        )
        available.update({name, py})
        if mode == "yoy":
            expanded.append(
                {
                    "name": f"{name}_yoy",
                    "expr": f"MEASURE({name}) / NULLIF(MEASURE({py}), 0) - 1",
                    "display_name": _label(item, "YoY"),
                }
            )
        elif mode == "yoy_pts":
            expanded.append(
                {
                    "name": f"{name}_yoy_pts",
                    "expr": f"MEASURE({name}) - MEASURE({py})",
                    "display_name": _label(item, "YoY (pts)"),
                }
            )
    return expanded


RETIRE_FILE = "retire.yml"
RETIRE_SCHEMAS = ("gold", "semantic")


def load_retired(directory: str | Path, published: list[str] | tuple[str, ...] = ()) -> tuple:
    """Views listed in ``<directory>/retire.yml`` (``retire:``), validated.

    ``published`` are the view names this project still publishes (to ``semantic``); a
    retired ``semantic`` view with one of those names is refused.
    """
    import yaml

    from platform_common.retire import parse_retired, validate_retired

    path = Path(directory) / RETIRE_FILE
    if not path.is_file():
        return ()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    retired = parse_retired(data.get("retire"))
    problems = validate_retired(
        retired, RETIRE_SCHEMAS, built=[("semantic", name) for name in published]
    )
    problems += [
        f"retire {r.schema}.{r.name}: only views can be retired here (type: view)"
        for r in retired
        if r.type != "view"
    ]
    if problems:
        details = "\n  ".join(problems)
        raise ValueError(f"{path}:\n  {details}")
    return retired


def load_plain_views(directory: str | Path) -> list[tuple[str, str]]:
    """``*.sql`` files next to the metric views: plain views published to the same schema
    (e.g. a dashboard's data-coverage rows), so business users never need gold access.
    Returns (name, SELECT) pairs; the file stem is the view name."""
    return [
        (validate_identifier(path.stem), path.read_text(encoding="utf-8"))
        for path in sorted(Path(directory).glob("*.sql"))
    ]


def plain_view_statement(
    name: str, select: str, catalog: str, schema: str, values: Mapping[str, str]
) -> str:
    body = render(select, values).strip().rstrip(";")
    return f"CREATE OR REPLACE VIEW {qualified_name(catalog, schema, name)} AS\n{body}"


def create_statement(
    definition: MetricViewDefinition, catalog: str, schema: str, values: Mapping[str, str]
) -> str:
    body = render(definition.yaml_text, values).rstrip()
    if "$$" in body:
        raise ValueError(f"{definition.name}: YAML must not contain '$$'")
    target = qualified_name(catalog, schema, definition.name)
    return f"CREATE OR REPLACE VIEW {target}\nWITH METRICS\nLANGUAGE YAML\nAS $$\n{body}\n$$"


def dimension_items(spec: Mapping[str, object]) -> list[Mapping[str, object]]:
    # "fields" is the current key; "dimensions" is accepted as a synonym.
    items = spec.get("dimensions", spec.get("fields", []))
    return list(items) if isinstance(items, list) else []


def measure_items(spec: Mapping[str, object]) -> list[Mapping[str, object]]:
    """The measures, with generated ``_py`` / ``_yoy`` measures expanded."""
    items = spec.get("measures", [])
    if not isinstance(items, list):
        return []
    return expand_measures(items) if any(_is_generator(i) for i in items) else list(items)


def dimension_names(spec: Mapping[str, object]) -> set[str]:
    return {str(item.get("name")) for item in dimension_items(spec)}


def measure_names(spec: Mapping[str, object]) -> set[str]:
    return {str(item.get("name")) for item in measure_items(spec)}


def validate_spec(spec: Mapping[str, object]) -> list[str]:
    """Structural checks that catch common mistakes before they reach the workspace.

    Returns a list of problems (empty when valid). Databricks performs the authoritative
    validation when the view is created; this is a fast local safety net.
    """
    problems: list[str] = []
    if str(spec.get("version")) not in SUPPORTED_VERSIONS:
        problems.append(f"version must be one of {sorted(SUPPORTED_VERSIONS)}")
    if not isinstance(spec.get("source"), str) or not str(spec.get("source")).strip():
        problems.append("source must be a non-empty string")
    if "dimensions" in spec and "fields" in spec:
        problems.append("use either 'dimensions' or 'fields', not both")
    try:
        measures = measure_items(spec)
    except ValueError as exc:
        return [*problems, str(exc)]
    if not measures:
        problems.append("at least one measure is required")

    seen: set[str] = set()
    defined_measures: set[str] = set()
    for kind, items in (("dimension", dimension_items(spec)), ("measure", measures)):
        for item in items:
            name, expr = item.get("name"), item.get("expr")
            if not isinstance(name, str) or not name:
                problems.append(f"{kind} without a name: {item!r}")
                continue
            if not isinstance(expr, str) or not expr.strip():
                problems.append(f"{kind} {name!r} has no expr")
                continue
            if name in seen:
                problems.append(f"duplicate name {name!r}")
            seen.add(name)
            if kind == "measure":
                for ref in _MEASURE_REF.findall(expr):
                    if ref not in defined_measures:
                        problems.append(f"measure {name!r} references {ref!r} before it is defined")
                defined_measures.add(name)
            elif _MEASURE_REF.search(expr):
                problems.append(f"dimension {name!r} must not use MEASURE()")
    return problems
