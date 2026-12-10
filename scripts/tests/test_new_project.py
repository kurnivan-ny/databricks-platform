"""scripts/new_project.sh: run it on a copy of the repo skeleton and check the result."""

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="bash not available")


@pytest.fixture
def repo(tmp_path):
    shutil.copytree(REPO / "templates", tmp_path / "templates")
    (tmp_path / "scripts").mkdir()
    shutil.copy(REPO / "scripts" / "new_project.sh", tmp_path / "scripts" / "new_project.sh")
    (tmp_path / "projects").mkdir()
    return tmp_path


def run(repo, *args):
    return subprocess.run(
        [BASH, "scripts/new_project.sh", *args], cwd=repo, capture_output=True, text=True
    )


def test_creates_a_project_with_every_token_replaced(repo):
    result = run(repo, "inventory")
    assert result.returncode == 0, result.stderr
    project = repo / "projects" / "inventory"
    names = {p.relative_to(project).as_posix() for p in project.rglob("*") if p.is_file()}
    assert "src/metric_views/inventory_metrics.yaml" in names
    assert "src/tables/silver/inventory_todo_clean.sql" in names
    assert not [n for n in names if "__PROJECT__" in n]
    for path in project.rglob("*"):
        if path.is_file():
            assert "__PROJECT__" not in path.read_text(encoding="utf-8"), path
    resources = (project / "resources" / "__init__.py").read_text(encoding="utf-8")
    assert 'daily_job_resources(\n    "inventory",' in resources
    bundle = (project / "databricks.yml").read_text(encoding="utf-8")
    assert "name: inventory" in bundle
    assert "python:\n  venv_path: ../../.venv" in bundle
    assert "Fill in the TODO(new-project) markers" in result.stdout


def test_generated_configs_are_valid(repo):
    from platform_common.dq import load_dq_config, validate_dq_config
    from platform_common.ingestion import load_sources, validate_sources
    from platform_common.tables import load_registry, validate_registry

    assert run(repo, "finance").returncode == 0
    src = repo / "projects" / "finance" / "src"
    values = {"catalog": "dev", "bronze_schema": "b", "silver_schema": "s", "gold_schema": "g"}
    assert validate_sources(load_sources(src / "ingestion" / "sources.yml")) == []
    assert validate_registry(load_registry(src / "tables" / "tables.yml")) == []
    assert validate_dq_config(load_dq_config(src / "quality" / "dq_checks.yml", values)) == []


@pytest.mark.parametrize("name", ["Bad", "1x", "a-b", "governance", "x"])
def test_rejects_bad_or_reserved_names(repo, name):
    result = run(repo, name)
    assert result.returncode != 0
    assert not (repo / "projects" / name).exists()


def test_refuses_to_overwrite(repo):
    assert run(repo, "inventory").returncode == 0
    again = run(repo, "inventory")
    assert again.returncode != 0 and "already exists" in again.stderr
