"""Every GitHub Actions workflow must be valid YAML: GitHub skips an invalid file silently
(the run shows only the file path and fails), so CI would not run at all."""

from pathlib import Path

import pytest
import yaml

WORKFLOWS = sorted((Path(__file__).resolve().parents[2] / ".github" / "workflows").glob("*.yml"))


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_workflow_is_valid_yaml_with_jobs(path):
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict) and data.get("jobs"), path.name
    # PyYAML reads the `on:` key as True
    assert data.get("on", data.get(True)), f"{path.name}: no trigger"


def test_prod_deploys_only_code_that_is_on_main():
    text = (WORKFLOWS[0].parent / "deploy-prod.yml").read_text(encoding="utf-8")
    triggers = yaml.safe_load(text).get("on") or yaml.safe_load(text).get(True)
    assert triggers["push"]["branches"] == ["main"]
    assert "merge-base --is-ancestor" in text and "origin/main" in text
    # user input reaches the shell through env, never inline in the script
    assert "${{ inputs." not in text.split("run: |", 1)[1]
