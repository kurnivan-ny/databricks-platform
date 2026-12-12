"""Every business dashboard is generated from its spec and follows the Sales design."""

import json
import shutil

import pytest
from build_dashboards import ROOT, main, output_path, specs, stale
from platform_common.dashboards import build_file
from platform_common.dashboards.theme import UI_SETTINGS

SPECS = specs()


def test_every_business_dashboard_has_a_spec():
    names = {p.name.removesuffix(".spec.yml") for p in SPECS}
    assert {"sales_overview", "inventory_overview", "finance_overview", "scm_overview"} <= names
    assert {"store_ops_overview", "merchandising_overview"} <= names


@pytest.mark.parametrize("spec", SPECS, ids=lambda p: p.parent.parent.name)
def test_committed_json_matches_the_spec(spec):
    assert not stale(spec), f"run python scripts/build_dashboards.py generate ({spec.name})"


@pytest.mark.parametrize("spec", SPECS, ids=lambda p: p.parent.parent.name)
def test_design_rules(spec):
    board = build_file(spec)
    assert board["uiSettings"] == UI_SETTINGS
    pages = {p["displayName"]: p for p in board["pages"]}
    assert "About" in pages, "every dashboard explains itself on an About page"
    assert [p["pageType"] for p in board["pages"]][-1] == "PAGE_TYPE_GLOBAL_FILTERS"
    for title, page in pages.items():
        if page["pageType"] != "PAGE_TYPE_CANVAS" or title == "About":
            continue
        cards = [
            w
            for w in page["layout"]
            if w["widget"].get("spec", {}).get("widgetType") == "counter"
            and "target" in w["widget"]["spec"]["encodings"]
        ]
        assert len(cards) == 6, f"{title}: six KPI cards"
        assert {(c["position"]["y"], c["position"]["width"]) for c in cards} == {(2, 2)}
    about = [w["widget"] for w in pages["About"]["layout"]]
    assert any(
        w.get("queries", [{}])[0].get("query", {}).get("datasetName") == "data_status"
        for w in about
    )
    assert any(w["name"] == "about_owner" for w in about)


def test_the_theme_is_the_sales_theme():
    sales = json.loads(
        (ROOT / "projects/sales/dashboards/sales_overview.lvdash.json").read_text(encoding="utf-8")
    )
    assert sales["uiSettings"] == UI_SETTINGS


def test_generate_and_check(tmp_path, monkeypatch, capsys):
    spec = next(p for p in SPECS if p.parent.parent.name == "finance")
    project = tmp_path / "projects" / "finance" / "dashboards"
    project.mkdir(parents=True)
    copy = project / spec.name
    shutil.copy(spec, copy)
    monkeypatch.setattr("build_dashboards.ROOT", tmp_path)
    monkeypatch.setattr("build_dashboards.specs", lambda root=None, project=None: [copy])

    assert main(["check"]) == 1  # no JSON yet
    assert main(["generate"]) == 0
    assert output_path(copy).exists()
    assert main(["check"]) == 0
    output_path(copy).write_text("{}", encoding="utf-8")
    assert main(["check"]) == 1
    assert "out of date" in capsys.readouterr().err
