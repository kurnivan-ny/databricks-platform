"""Static checks of the Genie space template (no workspace needed)."""

import json
import re

import yaml
from platform_common.metric_views import dimension_names, measure_names


def load(project_dir):
    path = project_dir / "genie" / "sales_assistant.geniespace.json"
    return json.loads(path.read_text(encoding="utf-8"))


def metric_views(project_dir):
    return {
        p.stem: yaml.safe_load(p.read_text(encoding="utf-8"))
        for p in (project_dir / "src" / "metric_views").glob("*.yaml")
    }


def test_data_sources_are_this_projects_metric_views_with_tokens(project_dir):
    space = load(project_dir)
    names = [t["identifier"] for t in space["data_sources"]["tables"]]
    assert names == sorted(names)
    assert {n.removeprefix("__CATALOG__.__SEMANTIC_SCHEMA__.") for n in names} == set(
        metric_views(project_dir)
    )


def test_ids_are_unique_hex_and_sorted(project_dir):
    space = load(project_dir)
    groups = [
        space["config"]["sample_questions"],
        space["instructions"]["text_instructions"],
        space["instructions"]["example_question_sqls"],
    ]
    ids = [item["id"] for group in groups for item in group]
    assert len(ids) == len(set(ids))
    assert all(re.fullmatch(r"[0-9a-f]{32}", i) for i in ids)
    for group in groups:
        assert [i["id"] for i in group] == sorted(i["id"] for i in group)


def test_example_sql_uses_only_existing_measures_and_dimensions(project_dir):
    views = metric_views(project_dir)
    for example in load(project_dir)["instructions"]["example_question_sqls"]:
        sql = "".join(example["sql"])
        view = re.search(r"__CATALOG__\.__SEMANTIC_SCHEMA__\.(\w+)", sql).group(1)
        spec = views[view]
        for measure in re.findall(r"MEASURE\((\w+)\)", sql):
            assert measure in measure_names(spec), (view, measure)
        group_by = re.search(r"GROUP BY (.+?)(?:\n|$)", sql).group(1)
        for column in [c.strip() for c in group_by.split(",")]:
            assert column in dimension_names(spec), (view, column)


def test_instructions_mention_measure_syntax_and_cost_masking(project_dir):
    text = "".join(load(project_dir)["instructions"]["text_instructions"][0]["content"])
    assert "MEASURE(" in text
    assert "cogs, gross_margin and gross_margin_pct are empty" in text
