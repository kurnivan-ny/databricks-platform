"""Every business dashboard is generated from its spec and follows the Sales design."""

import json
import shutil

import pytest
from build_dashboards import ROOT, main, output_path, specs, stale
from platform_common.dashboards import build_file
from platform_common.dashboards.spec import load
from platform_common.dashboards.theme import UI_SETTINGS
from platform_common.kpi_catalog import about_markdown, base_name, shown_kpis
from platform_common.kpi_catalog import load as load_catalog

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


def _about_definitions(spec):
    widgets = [
        w
        for page in load(spec)["pages"]
        if page["title"] == "About"
        for w in page["widgets"]
        if w["type"] == "kpi_definitions"
    ]
    assert len(widgets) == 1, "the About page needs one kpi_definitions widget"
    return widgets[0]["name"]


@pytest.mark.parametrize("spec", SPECS, ids=lambda p: p.parent.parent.name)
def test_about_kpi_definitions_equal_the_catalog(spec):
    """The committed About text is the catalog text of the KPIs the dashboard reads."""
    name = _about_definitions(spec)
    board = json.loads(output_path(spec).read_text(encoding="utf-8"))
    lines = next(
        w["widget"]["multilineTextboxSpec"]["lines"]
        for page in board["pages"]
        for w in page["layout"]
        if w["widget"]["name"] == name
    )
    assert "".join(lines) == about_markdown(load(spec), load_catalog())


# KPI cards that still have no catalog entry (volumes, bases and health scores). Add the entry
# to catalog/kpis.yml and delete the name here; new cards must not be added to this list.
CARDS_WITHOUT_ENTRY = {
    "crm": {
        "contacted_members",
        "open_rate",
        "attributed_net_sales",
        "campaign_cost",
        "resolved_tickets",
        "rated_tickets",
    },
    "finance": {
        "net_sales_budgeted",
        "opex_actual_budgeted",
        "rent_actual",
        "staff_actual",
        "utilities_actual",
        "marketing_actual",
    },
    "forecasting": {
        "abs_error",
        "biased_series_weeks",
        "forecast_units_h1",
        "forecast_units_h2",
        "forecast_units_h3",
        "forecast_units_h4",
        "forecast_net_sales_h1",
    },
    "inventory": {"stockout_days"},
    "merchandising": {
        "promo_units",
        "promo_discounts",
        "product_net_sales",
        "product_gross_margin_pct",
        "price_checks",
        "otb_received",
    },
    "retail_overview": {
        "net_sales_budgeted",
        "health_gm_after_losses",
        "health_nps",
        "health_audit",
        "health_staffing",
        "recent_critical_alerts",
        "recent_stores_alerting",
        "alerts",
        "warning_alerts",
        "stores_to_replenish",
        "replenish_stock_units",
        "net_sales_total",
        "net_sales_online",
        "gross_margin_total",
    },
    "sales": {
        "comp_net_sales",
        "comp_store_weekday_net_sales",
        "aligned_transactions",
        "weekday_transactions",
    },
    "scm": {
        "avg_trip_fill_pct",
        "days_over_90_pct",
        "avg_supplier_days",
        "avg_dc_processing_days",
        "avg_transit_days",
    },
    "store_ops": {
        "missed_shifts",
        "scheduled_hours",
        "joiners",
        "leavers",
        "trainings_completed",
        "avg_scheduled_staff",
    },
}


@pytest.mark.parametrize("spec", SPECS, ids=lambda p: p.parent.parent.name)
def test_every_kpi_card_has_a_catalog_entry_and_is_defined_on_about(spec):
    data = load(spec)
    catalog = load_catalog()
    names = {k["name"] for k in catalog}
    shown = {k["name"] for k in shown_kpis(data, catalog)}
    cards = [w["measure"] for page in data["pages"] for w in page["widgets"] if w["type"] == "kpi"]
    allowed = CARDS_WITHOUT_ENTRY.get(spec.parent.parent.name, set())
    missing = {m for m in cards if base_name(m, names) is None}
    assert missing <= allowed, f"KPI cards without a catalog entry: {sorted(missing - allowed)}"
    assert allowed <= missing, (
        f"now in the catalog, remove from the list: {sorted(allowed - missing)}"
    )
    assert {base_name(m, names) for m in cards} - {None} <= shown


def test_a_stale_about_text_is_caught(tmp_path):
    spec = tmp_path / "projects" / "sales" / "dashboards" / "sales_overview.spec.yml"
    spec.parent.mkdir(parents=True)
    source = next(p for p in SPECS if p.parent.parent.name == "sales")
    shutil.copy(source, spec)
    shutil.copy(output_path(source), output_path(spec))
    assert not stale(spec)
    board = json.loads(output_path(spec).read_text(encoding="utf-8"))
    for page in board["pages"]:
        for w in page["layout"]:
            if w["widget"]["name"] == "about_kpis":
                w["widget"]["multilineTextboxSpec"]["lines"][2] = "- **Net sales:** old text\n"
    output_path(spec).write_text(json.dumps(board), encoding="utf-8")
    assert stale(spec)
