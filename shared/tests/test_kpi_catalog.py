"""catalog/kpis.yml agrees with the metric views.

* Every ``status: existing`` KPI exists in each view it lists.
* In its first (home) view, the comparison measures match ``compare``: ``yoy`` needs
  ``<name>_py`` and ``<name>_yoy``, ``yoy_pts`` needs ``<name>_py`` and ``<name>_yoy_pts``.
* In no view does a KPI carry the other kind of change (``_yoy`` on a ``yoy_pts`` KPI and
  the reverse), and a KPI without ``compare`` has no ``_yoy`` / ``_yoy_pts`` anywhere
  (a ``_py`` alone is allowed: cards may show last year without a change).
* One KPI name, one definition: names and labels are unique, targets carry a valid
  ``target_source``, and every measure named in docs/kpi-definitions.md exists in the catalog
  or in a metric view.
"""

import re
from collections import Counter
from pathlib import Path

import pytest
import yaml
from platform_common.metric_views import measure_names

ROOT = Path(__file__).resolve().parents[2]
CHANGE = {"yoy": "_yoy", "yoy_pts": "_yoy_pts"}


def _views() -> dict[str, set[str]]:
    return {
        path.stem: measure_names(yaml.safe_load(path.read_text(encoding="utf-8")))
        for path in ROOT.glob("projects/*/src/metric_views/*.yaml")
    }


def _catalog() -> list[dict]:
    return yaml.safe_load((ROOT / "catalog" / "kpis.yml").read_text(encoding="utf-8"))["kpis"]


VIEWS = _views()
CATALOG = _catalog()
EXISTING = [k for k in CATALOG if k.get("status") == "existing"]
FIELDS = {
    "name", "domain", "label", "definition", "formula", "unit", "better", "owner_role",
    "status", "views", "compare", "confidential", "target", "target_source",
}  # fmt: skip


def test_catalog_lists_existing_kpis():
    assert EXISTING


@pytest.mark.parametrize("kpi", EXISTING, ids=lambda k: k["name"])
def test_existing_kpi_matches_its_views(kpi):
    name, compare, views = kpi["name"], kpi.get("compare", "none"), kpi.get("views") or []
    assert views, f"{name}: existing KPI without views"
    for view in views:
        assert view in VIEWS, f"{name}: unknown view {view}"
        measures = VIEWS[view]
        assert name in measures, f"{name} missing in {view}"
        for mode, suffix in CHANGE.items():
            if mode != compare:
                assert f"{name}{suffix}" not in measures, f"{view}.{name}{suffix} vs {compare}"
    if compare in CHANGE:
        home = VIEWS[views[0]]
        for suffix in ("_py", CHANGE[compare]):
            assert f"{name}{suffix}" in home, f"{views[0]}.{name}{suffix} missing"


def test_names_are_unique():
    dupes = [n for n, c in Counter(k["name"] for k in CATALOG).items() if c > 1]
    assert not dupes, f"one KPI name = one definition, duplicated: {dupes}"


def test_labels_are_unique():
    dupes = [n for n, c in Counter(k["label"].lower() for k in CATALOG).items() if c > 1]
    assert not dupes, f"two KPIs share a label, rename one: {dupes}"


def test_entries_have_only_known_fields():
    """A stray key means a formula or definition with an unquoted comma broke the YAML."""
    bad = {k["name"]: sorted(set(k) - FIELDS) for k in CATALOG if set(k) - FIELDS}
    assert not bad, bad


def test_targets_name_their_source():
    for kpi in CATALOG:
        assert kpi.get("target_source", "placeholder") in (
            "placeholder",
            "data_derived",
            "agreed",
        ), kpi["name"]
        if "target_source" in kpi:
            assert "target" in kpi, f"{kpi['name']}: target_source without a target"


def test_documented_measures_exist():
    """Measures named in docs/kpi-definitions.md (first two table cells) are in the catalog or a
    metric view, so the page cannot keep a renamed or removed KPI."""
    known = {k["name"] for k in CATALOG}.union(*VIEWS.values())
    not_measures = {"core_sku", "purchase_type"}  # columns mentioned in a KPI label
    text = (ROOT / "docs" / "kpi-definitions.md").read_text(encoding="utf-8")
    documented: set[str] = set()
    for line in text.splitlines():
        if line.startswith("|") and not line.startswith("|---"):
            for cell in [c.strip() for c in line.strip("|").split("|")][:2]:
                if re.fullmatch(r"`[a-z0-9_]+`", cell):
                    documented.add(cell.strip("`"))
                for group in re.findall(r"\(((?:`[a-z0-9_]+`(?:, )?)+)\)", cell):
                    documented.update(re.findall(r"[a-z0-9_]+", group))
    unknown = {n for n in documented - known - not_measures if not n.startswith(("fct_", "scm_"))}
    assert not unknown, f"documented but not in the catalog or a metric view: {sorted(unknown)}"
