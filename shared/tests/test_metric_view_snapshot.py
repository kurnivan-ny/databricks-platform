"""Pins every metric view measure (name and expression) after ``compare:`` expansion.

A KPI change is deliberate: change the YAML, then refresh the snapshot and review its diff::

    UPDATE_SNAPSHOTS=1 python -m pytest shared/tests/test_metric_view_snapshot.py
"""

import json
import os
import re
from pathlib import Path

import yaml
from platform_common.metric_views import measure_items

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = Path(__file__).parent / "fixtures" / "metric_view_measures.json"


def expanded_measures() -> dict[str, dict[str, str]]:
    views = {}
    for path in sorted(ROOT.glob("projects/*/src/metric_views/*.yaml")):
        spec = yaml.safe_load(path.read_text(encoding="utf-8"))
        views[path.stem] = {
            str(m["name"]): re.sub(r"\s+", " ", str(m["expr"])).strip() for m in measure_items(spec)
        }
    return views


def test_expanded_measures_match_the_snapshot():
    current = expanded_measures()
    if os.environ.get("UPDATE_SNAPSHOTS") == "1":
        SNAPSHOT.parent.mkdir(exist_ok=True)
        SNAPSHOT.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    pinned = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert set(current) == set(pinned)
    for view, measures in pinned.items():
        assert current[view] == measures, view
