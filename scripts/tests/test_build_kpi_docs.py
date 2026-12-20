"""docs/kpi-catalog.md is generated from catalog/kpis.yml and must not drift."""

from build_kpi_docs import CATALOG, DOMAINS, load, main, render, stale, target_text


def test_committed_doc_matches_the_catalog():
    assert not stale(), "run python scripts/build_kpi_docs.py generate"


def test_every_kpi_is_listed_once():
    text = render(load())
    for kpi in load():
        assert text.count(f"** `{kpi['name']}`") == 1, kpi["name"]


def test_every_domain_has_a_section():
    assert {k["domain"] for k in load()} <= set(DOMAINS)


def test_target_source_defaults():
    assert target_text({"target": 0.9, "unit": "pct"}) == "90 % (placeholder)"
    assert target_text({"target": {"table": "a.b"}}) == "per month (`a.b`), agreed"
    assert target_text({"target": 3, "target_source": "agreed"}) == "3 (agreed)"


def test_check_fails_on_a_stale_doc(tmp_path, monkeypatch):
    stale_doc = tmp_path / "kpi-catalog.md"
    stale_doc.write_text("old", encoding="utf-8")
    assert stale(stale_doc, CATALOG)
    monkeypatch.setattr("build_kpi_docs.OUTPUT", stale_doc)
    assert main(["check"]) == 1
