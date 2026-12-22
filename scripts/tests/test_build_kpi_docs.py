"""docs/kpi-catalog.md is generated from catalog/kpis.yml and must not drift."""

import json

from build_kpi_docs import (
    CATALOG,
    DOMAINS,
    GENIE_SPACE,
    genie_stale,
    load,
    main,
    render,
    render_genie,
    stale,
    target_text,
)
from platform_common.kpi_catalog import GLOSSARY_HEADER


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


def test_genie_glossary_matches_the_catalog():
    assert not genie_stale(), "run python scripts/build_kpi_docs.py generate"


def test_genie_glossary_lists_every_existing_sales_kpi():
    space = json.loads(GENIE_SPACE.read_text(encoding="utf-8"))
    text = "".join(space["instructions"]["text_instructions"][0]["content"])
    for kpi in load():
        if kpi["domain"] == "sales" and kpi["status"] == "existing":
            assert f"- {kpi['name']} ({kpi['label']}): {kpi['definition']}" in text, kpi["name"]


def test_genie_generation_keeps_the_other_instructions_and_is_idempotent():
    space = json.loads(GENIE_SPACE.read_text(encoding="utf-8"))
    once = json.loads(json.dumps(render_genie(space, load())))
    twice = render_genie(json.loads(json.dumps(once)), load())
    assert once == twice
    content = once["instructions"]["text_instructions"][0]["content"]
    assert content[0].startswith("You answer questions about retail sales")
    assert any(line.startswith("* sales_store_metrics:") for line in content)
    assert content[-1].startswith("* Access is limited per user")
    assert content.index(GLOSSARY_HEADER) < next(
        i for i, line in enumerate(content) if line.startswith("* Query metric views")
    )


def test_genie_check_fails_on_a_stale_glossary(tmp_path, monkeypatch):
    space = json.loads(GENIE_SPACE.read_text(encoding="utf-8"))
    content = space["instructions"]["text_instructions"][0]["content"]
    start = content.index(GLOSSARY_HEADER)
    content[start + 1] = "- net_sales (Net sales): an old definition.\n"
    stale_space = tmp_path / "space.json"
    stale_space.write_text(json.dumps(space, indent=2, ensure_ascii=False) + "\n", "utf-8")
    assert genie_stale(stale_space, CATALOG)
    monkeypatch.setattr("build_kpi_docs.GENIE_SPACE", stale_space)
    assert main(["check"]) == 1
