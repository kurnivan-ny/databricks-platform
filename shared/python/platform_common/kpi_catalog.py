"""Read catalog/kpis.yml and turn its entries into text for dashboards and Genie.

The catalog is the single source of truth for KPI names, labels, definitions, formulas,
direction and targets. Generators (docs page, dashboard About pages, Genie instructions)
all format entries through this module, so the wording cannot drift between them.
"""

# ruff: noqa: RUF001  (typographic dashes and arrows in the text)
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

CATALOG = Path(__file__).resolve().parents[3] / "catalog" / "kpis.yml"
BETTER = {"up": "↑ higher", "down": "↓ lower", "neutral": "– neutral"}
BETTER_WORDS = {"up": "higher is better", "down": "lower is better", "neutral": "neutral"}
_SUFFIXES = ("_yoy_pts", "_yoy", "_py")
_MEASURE = re.compile(r"MEASURE\((\w+)\)")


def load(path: Path = CATALOG) -> list[dict[str, Any]]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["kpis"]


def target_source(kpi: dict[str, Any]) -> str:
    """Explicit `target_source`, else agreed for a target table and placeholder for a number."""
    if "target_source" in kpi:
        return kpi["target_source"]
    return "agreed" if isinstance(kpi["target"], dict) else "placeholder"


def target_text(kpi: dict[str, Any]) -> str:
    target = kpi.get("target")
    if target is None:
        return ""
    source = target_source(kpi)
    if isinstance(target, dict):
        return f"per month (`{target['table']}`), {source}"
    value = f"{target * 100:g} %" if kpi.get("unit") == "pct" else f"{target:g}"
    return f"{value} ({source})"


def _sentence(text: str) -> str:
    text = " ".join(str(text).split())
    return text if text.endswith((".", "!", "?")) else text + "."


def glossary_line(kpi: dict[str, Any], with_views: bool = False) -> str:
    """One catalog entry as a plain-text line: name, definition, formula, direction, target."""
    parts = [
        _sentence(kpi["definition"]),
        f"Formula: {_sentence(kpi['formula'])}",
        f"Direction: {BETTER_WORDS[kpi['better']]}.",
    ]
    if kpi.get("target") is not None:
        parts.append(f"Target: {target_text(kpi).replace('`', '')}.")
    if kpi.get("confidential"):
        parts.append("Needs cost access.")
    if with_views and kpi.get("views"):
        parts.append(f"Views: {', '.join(kpi['views'])}.")
    return " ".join(parts)


def base_name(token: str, names: set[str]) -> str | None:
    """The catalog name a measure token stands for (`net_sales_yoy` -> `net_sales`)."""
    if token in names:
        return token
    for suffix in _SUFFIXES:
        if token.endswith(suffix) and token[: -len(suffix)] in names:
            return token[: -len(suffix)]
    return None


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, (list, tuple)):
        return [s for v in value for s in _strings(v)]
    return []


def measure_tokens(spec: dict[str, Any]) -> set[str]:
    """Every measure a dashboard spec reads: MEASURE(x) in dataset SQL and field names in
    the chart, card and table widgets (text widgets are prose and are skipped)."""
    tokens: set[str] = set()
    for dataset in spec["datasets"]:
        tokens.update(_MEASURE.findall(dataset.get("sql", "")))
    for page in spec["pages"]:
        for widget in page["widgets"]:
            if widget["type"] in ("text", "kpi_definitions", "filter"):
                continue
            tokens.update(s for s in _strings(widget) if re.fullmatch(r"\w+", s))
    return tokens


def shown_kpis(spec: dict[str, Any], kpis: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Catalog entries a dashboard shows, in catalog order."""
    by_name = {k["name"]: k for k in kpis}
    names = set(by_name)
    found = {base_name(t, names) for t in measure_tokens(spec)} - {None}
    return [k for k in kpis if k["name"] in found]


def about_markdown(spec: dict[str, Any], kpis: list[dict[str, Any]] | None = None) -> str:
    """The About page's KPI definitions, built from the catalog."""
    shown = shown_kpis(spec, kpis if kpis is not None else load())
    lines = ["### KPI definitions", ""]
    lines += [f"- **{k['label']}:** {glossary_line(k)}" for k in shown]
    lines += [
        "",
        "From the KPI catalog (`catalog/kpis.yml`). A target marked placeholder is a stand-in, "
        "not agreed with the KPI owner.",
    ]
    return "\n".join(lines) + "\n"


def estimate_height(markdown: str, width: int = 12) -> int:
    """Grid rows a text box needs (about 14 characters per column per line, 2.5 lines per row)."""
    per_line = 14 * width
    lines = sum(max(1, -(-len(line) // per_line)) for line in markdown.splitlines())
    return max(2, -(-lines * 2 // 5) + 1)


GLOSSARY_HEADER = (
    "KPI glossary (generated from catalog/kpis.yml; use these names with MEASURE()):\n"
)


def genie_glossary_lines(
    kpis: list[dict[str, Any]], domains: set[str], views: set[str]
) -> list[str]:
    """Instruction lines for the existing KPIs of the given domains or metric views."""
    chosen = [
        k
        for k in kpis
        if k.get("status") == "existing"
        and (k["domain"] in domains or set(k.get("views", [])) & views)
    ]
    lines = [GLOSSARY_HEADER]
    lines += [
        f"- {k['name']} ({k['label']}): {glossary_line(k, with_views=True)}\n" for k in chosen
    ]
    return lines
