"""catalog/kpis.yml agrees with the metric views.

* Every ``status: existing`` KPI exists in each view it lists.
* In its first (home) view, the comparison measures match ``compare``: ``yoy`` needs
  ``<name>_py`` and ``<name>_yoy``, ``yoy_pts`` needs ``<name>_py`` and ``<name>_yoy_pts``.
* In no view does a KPI carry the other kind of change (``_yoy`` on a ``yoy_pts`` KPI and
  the reverse), and a KPI without ``compare`` has no ``_yoy`` / ``_yoy_pts`` anywhere
  (a ``_py`` alone is allowed: cards may show last year without a change).
"""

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


def _existing() -> list[dict]:
    catalog = yaml.safe_load((ROOT / "catalog" / "kpis.yml").read_text(encoding="utf-8"))
    return [k for k in catalog["kpis"] if k.get("status") == "existing"]


VIEWS = _views()
EXISTING = _existing()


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
