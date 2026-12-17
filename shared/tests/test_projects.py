"""Platform rules every project bundle must follow, checked once for all projects.

Discovers ``projects/*/databricks.yml`` (and the project template), so a new project is
covered without copying a test file. Project-specific business rules stay in each
project's own tests.
"""

import importlib.util
import re
from pathlib import Path

import pytest
import yaml
from platform_common import job_entrypoint
from platform_common.bundle import daily_tasks, project_jobs
from platform_common.dq import load_dq_config, validate_dq_config
from platform_common.ingestion import load_sources, validate_sources
from platform_common.metric_views import load_definitions, validate_spec
from platform_common.tables import load_registry, validate_registry

REPO = Path(__file__).resolve().parents[2]
PROJECTS = sorted(p.parent for p in (REPO / "projects").glob("*/databricks.yml"))
# Projects with the daily data job (src/ + resources/__init__.py); governance and
# platform_ops have their own, different jobs in YAML.
DATA_PROJECTS = [p for p in PROJECTS if (p / "resources" / "__init__.py").is_file()]
VALUES = {
    "catalog": "dev",
    "bronze_schema": "bronze",
    "silver_schema": "silver",
    "gold_schema": "gold",
    "ops_schema": "ops",
}
HARDCODED_CATALOG = re.compile(r"\b(dev|prod)\.(bronze|silver|gold|ops|governance)\b")
TOKEN = re.compile(r"dapi[0-9a-f]{20,}")


def _ids(paths):
    return [p.name for p in paths]


def _bundle(project_dir: Path) -> dict:
    return yaml.safe_load((project_dir / "databricks.yml").read_text(encoding="utf-8"))


def _entrypoint(project_dir: Path):
    path = project_dir / "src" / "jobs" / "entrypoint.py"
    spec = importlib.util.spec_from_file_location(f"{project_dir.name}_entrypoint", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------------------ every bundle


def test_every_project_is_discovered():
    assert {"sales", "inventory", "finance", "scm", "crm", "governance", "platform_ops"} <= {
        p.name for p in PROJECTS
    }
    assert {"sales", "inventory", "finance", "scm", "crm"} <= {p.name for p in DATA_PROJECTS}
    assert "store_ops" in {p.name for p in DATA_PROJECTS}


def _cron_minutes(project: str) -> int:
    (job,) = project_jobs(REPO / "projects" / project).values()
    _, minute, hour, *_ = job["schedule"]["quartz_cron_expression"].split()
    return int(hour) * 60 + int(minute)


def test_daily_schedules_follow_the_data_dependencies():
    """A project runs after the projects whose gold it reads: store_ops reads core and sales,
    finance reads sales and store_ops (its staff cost)."""
    assert _cron_minutes("core") < _cron_minutes("sales") + 24 * 60  # core may run the day before
    assert _cron_minutes("sales") < _cron_minutes("store_ops") < _cron_minutes("finance")
    # inventory and merchandising read the sales product-day fact; merchandising also reads
    # inventory stock; scm reads the inventory DC stock fact.
    assert _cron_minutes("sales") < _cron_minutes("inventory") < _cron_minutes("scm")
    assert _cron_minutes("inventory") < _cron_minutes("merchandising")


@pytest.mark.parametrize("project_dir", PROJECTS, ids=_ids(PROJECTS))
def test_bundle_targets_follow_the_platform_rules(project_dir):
    bundle = _bundle(project_dir)
    assert bundle["bundle"]["name"] == project_dir.name
    dev, prod = bundle["targets"]["dev"], bundle["targets"]["prod"]
    assert dev["variables"]["catalog"] == "dev" and prod["variables"]["catalog"] == "prod"
    assert prod["mode"] == "production"
    for name, target in (("dev", dev), ("prod", prod)):
        assert target["workspace"]["root_path"] == (
            f"/Workspace/databricks-platform/{name}/${{bundle.name}}"
        )
        assert target["presets"]["tags"]["environment"] == name
        assert target["presets"]["tags"]["project"] == project_dir.name
    # PROD keeps plain names; the environment lives in tags and the folder.
    assert bundle["variables"]["name_prefix"]["default"] == ""
    assert "name_prefix" not in prod.get("variables", {})
    assert dev["variables"]["name_prefix"] == "[dev] "
    # Only the deployer manages PROD; everyone else views.
    assert {"level": "CAN_VIEW", "group_name": "users"} in prod["permissions"]


@pytest.mark.parametrize("project_dir", PROJECTS, ids=_ids(PROJECTS))
def test_no_workspace_host_or_tokens_committed(project_dir):
    for path in project_dir.rglob("*"):
        if path.is_file() and path.suffix in {".yml", ".yaml", ".py", ".json", ".sql"}:
            text = path.read_text(encoding="utf-8")
            assert not TOKEN.search(text), f"personal access token committed in {path}"
            if path.suffix in {".yml", ".yaml"}:
                assert not re.search(r"^\s*host:", text, re.M), path


# ------------------------------------------------------------------ data projects


@pytest.mark.parametrize("project_dir", DATA_PROJECTS, ids=_ids(DATA_PROJECTS))
def test_scaffold_is_filled_in(project_dir):
    """scripts/new_project.sh leaves TODO(new-project) markers: replace every one."""
    left = [
        str(p.relative_to(project_dir))
        for p in project_dir.rglob("*")
        if p.is_file()
        and p.suffix in {".yml", ".yaml", ".sql", ".py", ".md"}
        and "TODO(new-project)" in p.read_text(encoding="utf-8")
    ]
    assert not left, f"fill in the TODO(new-project) markers in: {left}"


@pytest.mark.parametrize("project_dir", DATA_PROJECTS, ids=_ids(DATA_PROJECTS))
def test_configs_are_valid(project_dir):
    src = project_dir / "src"
    assert validate_sources(load_sources(src / "ingestion" / "sources.yml")) == []
    assert validate_registry(load_registry(src / "tables" / "tables.yml")) == []
    assert validate_dq_config(load_dq_config(src / "quality" / "dq_checks.yml", VALUES)) == []
    for definition in load_definitions(src / "metric_views"):
        assert validate_spec(yaml.safe_load(definition.yaml_text)) == [], definition.name


@pytest.mark.parametrize("project_dir", DATA_PROJECTS, ids=_ids(DATA_PROJECTS))
def test_dev_clones_bronze_from_the_prod_share_and_each_env_has_its_own_neon_scope(project_dir):
    bundle = _bundle(project_dir)
    assert bundle["targets"]["dev"]["variables"]["bronze_snapshot_from"] == "prod_share"
    assert "bronze_snapshot_from" not in bundle["targets"]["prod"]["variables"]
    assert bundle["variables"]["bronze_snapshot_from"]["default"] == ""
    assert bundle["targets"]["dev"]["presets"]["trigger_pause_status"] == "PAUSED"
    for target in ("dev", "prod"):
        assert bundle["targets"][target]["variables"]["neon_secret_scope"] == f"neon-{target}"
    assert bundle["python"]["venv_path"] == "../../.venv"
    assert bundle["python"]["resources"] == ["resources:load_resources"]


@pytest.mark.parametrize("project_dir", DATA_PROJECTS, ids=_ids(DATA_PROJECTS))
def test_daily_job_is_the_shared_one(project_dir):
    name = project_dir.name
    dev = project_jobs(project_dir, "dev")
    prod = project_jobs(project_dir, "prod")
    assert set(dev) == set(prod) == {f"{name}_daily"}
    job_dev, job_prod = dev[f"{name}_daily"], prod[f"{name}_daily"]
    assert job_dev["name"] == f"${{var.name_prefix}}{name}_daily"
    assert job_dev["description"] and "TODO" not in job_dev["description"]
    keys = [t["task_key"] for t in job_dev["tasks"]]
    assert keys[:6] == [t["task_key"] for t in daily_tasks(False)]
    # Failures email the deploying user in PROD only (no address in the repository).
    assert "email_notifications" not in job_dev
    assert job_prod["email_notifications"] == {"on_failure": ["${workspace.current_user.userName}"]}


@pytest.mark.parametrize("project_dir", DATA_PROJECTS, ids=_ids(DATA_PROJECTS))
def test_job_tasks_use_known_entrypoint_commands(project_dir):
    entrypoint = _entrypoint(project_dir)
    assert project_dir.name == entrypoint.PROJECT
    commands = {**job_entrypoint.COMMANDS, **entrypoint.EXTRA}
    (job,) = project_jobs(project_dir).values()
    has_checks = any(t["task_key"] == "quality_checks" for t in job["tasks"])
    assert has_checks == ("quality-checks" in entrypoint.EXTRA)
    for task in job["tasks"]:
        params = task["spark_python_task"]["parameters"]
        assert task["spark_python_task"]["python_file"] == "src/jobs/entrypoint.py"
        assert params[0] in commands, task["task_key"]
        argv = [re.sub(r"\$\{[^}]+\}", "dev", p) for p in params]
        argv = [re.sub(r"\{\{[^}]+\}\}", "false", p) for p in argv]
        args = job_entrypoint.parse_args(project_dir.name, argv, commands)
        assert args.catalog == "dev"


@pytest.mark.parametrize("project_dir", DATA_PROJECTS, ids=_ids(DATA_PROJECTS))
def test_registry_reads_only_tables_built_before_or_by_other_projects(project_dir):
    """A table reads tables built earlier in its registry, ingested by the project, or
    published by another project (prefix of another project)."""
    registry = load_registry(project_dir / "src" / "tables" / "tables.yml")
    sources = load_sources(project_dir / "src" / "ingestion" / "sources.yml")
    built = {t.target for t in sources.tables}
    own = f"{project_dir.name}_"
    for spec in registry.tables:
        if spec.sql:
            sql = (registry.base_dir / spec.sql).read_text(encoding="utf-8")
            for referenced in re.findall(r"\$\{\w+\}\.\$\{\w+\}\.(\w+)", sql):
                if referenced.startswith(own):
                    assert referenced in built, f"{spec.name} reads {referenced} before it is built"
        built.add(spec.name)


@pytest.mark.parametrize("project_dir", DATA_PROJECTS, ids=_ids(DATA_PROJECTS))
def test_sql_has_no_hardcoded_catalogs(project_dir):
    for path in (project_dir / "src").rglob("*.sql"):
        assert not HARDCODED_CATALOG.search(path.read_text(encoding="utf-8")), path


@pytest.mark.parametrize("project_dir", PROJECTS, ids=_ids(PROJECTS))
def test_every_referenced_variable_is_defined(project_dir):
    """A ${var.x} without a variable fails only at deploy; catch it here. Projects with
    Python resources also need every variable the shared daily job uses."""
    defined = set(_bundle(project_dir).get("variables") or {})
    sources = [project_dir / "databricks.yml", *(project_dir / "resources").glob("*.yml")]
    if project_dir in DATA_PROJECTS:
        sources.append(REPO / "shared" / "python" / "platform_common" / "bundle.py")
    used = {
        name
        for path in sources
        for name in re.findall(r"\$\{var\.([A-Za-z_][A-Za-z0-9_]*)\}", path.read_text("utf-8"))
    }
    assert used <= defined, sorted(used - defined)


PERSONAL_COLUMNS = ("full_name", "first_name", "last_name", "email", "phone", "birth_date")


@pytest.mark.parametrize("project_dir", PROJECTS, ids=lambda p: p.name)
def test_personal_data_stays_in_bronze(project_dir):
    """No silver or gold SQL reads a personal column (decision: no pii tag, PII stays in
    bronze); comments are ignored."""
    for path in (project_dir / "src" / "tables").rglob("*.sql"):
        text = re.sub(r"--[^\n]*", "", path.read_text(encoding="utf-8")).lower()
        for column in PERSONAL_COLUMNS:
            assert not re.search(rf"\b{column}\b", text), (project_dir.name, path.name, column)


@pytest.mark.parametrize("project_dir", DATA_PROJECTS, ids=_ids(DATA_PROJECTS))
def test_every_gold_fact_checks_its_grain_is_unique(project_dir):
    """Each fct_* table has a uniqueness rule, so a join fan-out cannot double count silently."""
    src = project_dir / "src"
    registry = load_registry(src / "tables" / "tables.yml")
    config = load_dq_config(src / "quality" / "dq_checks.yml", VALUES)
    unique = {
        table.table
        for table in config.tables
        for check in table.checks
        if (check.get("check") or {}).get("function") == "is_unique"
    }
    facts = {t.name for t in registry.tables if t.layer == "gold" and t.name.startswith("fct_")}
    assert facts <= unique, f"no is_unique rule for: {sorted(facts - unique)}"
