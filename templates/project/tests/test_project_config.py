"""Static checks of the __PROJECT__ bundle (no workspace needed)."""

from pathlib import Path

import yaml
from platform_common.dq import load_dq_config, validate_dq_config
from platform_common.ingestion import load_sources, validate_sources
from platform_common.metric_views import load_definitions, validate_spec
from platform_common.tables import load_registry, validate_registry

VALUES = {
    "catalog": "dev",
    "bronze_schema": "bronze",
    "silver_schema": "silver",
    "gold_schema": "gold",
    "ops_schema": "ops",
}


def test_scaffold_is_filled_in(project_dir):
    """scripts/new_project.sh leaves TODO(new-project) markers: replace every one."""
    left = [
        str(p.relative_to(project_dir))
        for p in project_dir.rglob("*")
        if p.is_file()
        and p.suffix in {".yml", ".yaml", ".sql", ".py", ".md"}
        and "TODO(new-project)" in p.read_text(encoding="utf-8")
        and p.name != Path(__file__).name
    ]
    assert not left, f"fill in the TODO(new-project) markers in: {left}"


def test_configs_are_valid(project_dir):
    src = project_dir / "src"
    assert validate_sources(load_sources(src / "ingestion" / "sources.yml")) == []
    assert validate_registry(load_registry(src / "tables" / "tables.yml")) == []
    assert validate_dq_config(load_dq_config(src / "quality" / "dq_checks.yml", VALUES)) == []
    for definition in load_definitions(src / "metric_views"):
        assert validate_spec(yaml.safe_load(definition.yaml_text)) == [], definition.name


def test_bundle_follows_the_platform_rules(project_dir):
    bundle = yaml.safe_load((project_dir / "databricks.yml").read_text(encoding="utf-8"))
    name = bundle["bundle"]["name"]
    assert name == project_dir.name
    assert bundle["targets"]["dev"]["variables"]["bronze_snapshot_from"] == "prod"
    assert bundle["targets"]["prod"]["mode"] == "production"
    assert f"{name}_daily" in bundle["targets"]["prod"]["resources"]["jobs"]
    job = yaml.safe_load((project_dir / "resources" / "job.yml").read_text(encoding="utf-8"))
    assert f"{name}_daily" in job["resources"]["jobs"]
