import json
import shutil
from pathlib import Path

import pytest
from render_dashboards import (
    capture,
    cmd_capture,
    cmd_render,
    prune_genie_sources,
    render_text,
    target_values,
)

BUNDLE = {
    "variables": {"catalog": {"description": "x"}, "gold_schema": {"default": "gold"}},
    "targets": {
        "dev": {"variables": {"catalog": "dev"}},
        "prod": {"variables": {"catalog": "prod"}},
    },
}
SALES = Path(__file__).resolve().parents[2] / "projects" / "sales"


def test_target_values():
    assert target_values(BUNDLE, "prod") == {"__CATALOG__": "prod", "__GOLD_SCHEMA__": "gold"}
    with pytest.raises(SystemExit):
        target_values(BUNDLE, "qa")
    # a variable the bundle does not define is skipped; a template using it fails to render
    assert target_values({"targets": {"dev": {}}}, "dev") == {}
    with pytest.raises(ValueError, match="unrendered"):
        render_text("__CATALOG__.t", {})
    with pytest.raises(SystemExit):
        target_values({"targets": {"dev": {"variables": {"catalog": "a-b"}}}}, "dev")


def test_render_text_and_leftover_detection():
    values = {"__CATALOG__": "dev", "__GOLD_SCHEMA__": "gold"}
    assert render_text("__CATALOG__.__GOLD_SCHEMA__.mv", values) == "dev.gold.mv"
    with pytest.raises(ValueError):
        render_text("__CATALOG__", {"__CATALOG__": "__GOLD_SCHEMA__"})


def test_capture_restores_tokens():
    values = {"__CATALOG__": "dev", "__GOLD_SCHEMA__": "gold"}
    data = {
        "datasets": [{"asset_name": "dev.gold.mv"}, {"queryLines": ["SELECT * FROM dev.gold.t"]}]
    }
    out = capture(data, values)
    assert out["datasets"][0]["asset_name"] == "__CATALOG__.__GOLD_SCHEMA__.mv"
    assert out["datasets"][1]["queryLines"] == ["SELECT * FROM __CATALOG__.__GOLD_SCHEMA__.t"]


@pytest.mark.parametrize("target", ["dev", "prod"])
def test_render_capture_roundtrip_on_sales_project(tmp_path, target):
    project = tmp_path / "sales"
    shutil.copytree(SALES / "dashboards", project / "dashboards")
    shutil.copy(SALES / "databricks.yml", project / "databricks.yml")

    (rendered,) = cmd_render(project, target, lookup=lambda catalog, schema: None)
    data = json.loads(rendered.read_text(encoding="utf-8"))
    assert {d["asset_name"].split(".")[0] for d in data["datasets"] if "asset_name" in d} == {
        target
    }

    original = json.loads((project / "dashboards" / rendered.name).read_text(encoding="utf-8"))
    cmd_capture(project, target)
    assert (
        json.loads((project / "dashboards" / rendered.name).read_text(encoding="utf-8")) == original
    )


@pytest.mark.parametrize("target", ["dev", "prod"])
def test_genie_space_template_is_rendered_per_target(tmp_path, target):
    project = tmp_path / "sales"
    shutil.copytree(SALES / "genie", project / "genie")
    shutil.copy(SALES / "databricks.yml", project / "databricks.yml")

    (rendered,) = cmd_render(project, target, lookup=lambda catalog, schema: None)
    assert rendered.parent == project / ".build" / "genie"
    space = json.loads(rendered.read_text(encoding="utf-8"))
    assert {t["identifier"].split(".")[0] for t in space["data_sources"]["tables"]} == {target}
    assert "__CATALOG__" not in rendered.read_text(encoding="utf-8")


def test_genie_sources_not_yet_in_the_schema_are_left_out(tmp_path):
    project = tmp_path / "sales"
    shutil.copytree(SALES / "genie", project / "genie")
    shutil.copy(SALES / "databricks.yml", project / "databricks.yml")
    template = json.loads(
        (project / "genie" / "sales_assistant.geniespace.json").read_text(encoding="utf-8")
    )
    names = [
        t["identifier"].removeprefix("__CATALOG__.__SEMANTIC_SCHEMA__.")
        for t in template["data_sources"]["tables"]
    ]
    existing = set(names[1:])  # the first view is "new": not published yet

    (rendered,) = cmd_render(project, "dev", lookup=lambda catalog, schema: existing)
    space = json.loads(rendered.read_text(encoding="utf-8"))
    kept = {t["identifier"].split(".")[-1] for t in space["data_sources"]["tables"]}
    assert kept == existing
    for example in space["instructions"]["example_question_sqls"]:
        assert f".{names[0]}" not in "".join(example["sql"])


def test_prune_keeps_everything_when_the_lookup_fails():
    space = {"data_sources": {"tables": [{"identifier": "dev.semantic.a"}]}}
    assert prune_genie_sources(space, "dev.semantic.", None) == (space, [])
