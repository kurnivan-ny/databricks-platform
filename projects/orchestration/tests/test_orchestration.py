"""Static checks of the orchestrator job `retail_daily` (no workspace needed)."""

import re
from pathlib import Path

import pytest
import yaml
from platform_common.bundle import project_jobs

PROJECT = Path(__file__).resolve().parents[1]
PROJECTS = PROJECT.parent

# The dependency graph the orchestrator must implement: job -> the jobs it waits for
# (the transitive reduction of what each project reads from the others' gold).
EXPECTED = {
    "core": set(),
    "sales": {"core"},
    "store_ops": {"sales"},
    "inventory": {"sales"},
    "crm": {"store_ops"},  # reads sales; waits for store_ops only to keep two lanes
    "scm": {"inventory"},
    "merchandising": {"scm"},
    "finance": {"merchandising", "store_ops"},
    "retail_overview": {"finance", "crm"},
    "governance": {"retail_overview"},
}
# Which project's gold a table name belongs to.
OWNER = re.compile(
    r"\b(?:fct_)?(sales|store_ops|inventory|scm|merchandising|finance|crm)_[a-z_0-9]+|"
    r"\b(dim_customer)\b"
)


@pytest.fixture(scope="module")
def bundle():
    return yaml.safe_load((PROJECT / "databricks.yml").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def job():
    text = (PROJECT / "resources" / "retail_daily.yml").read_text(encoding="utf-8")
    return yaml.safe_load(text)["resources"]["jobs"]["retail_daily"]


def _tasks(job):
    return {t["task_key"]: t for t in job["tasks"]}


def _deps(task):
    return {d["task_key"] for d in task.get("depends_on", [])}


def _upstream(graph, key):
    seen, todo = set(), list(graph[key])
    while todo:
        item = todo.pop()
        if item not in seen:
            seen.add(item)
            todo.extend(graph[item])
    return seen


def test_dependency_graph(job):
    tasks = _tasks(job)
    assert {k: _deps(t) for k, t in tasks.items()} == EXPECTED


def test_every_task_runs_the_daily_job_of_its_project(bundle, job):
    for key, task in _tasks(job).items():
        var = task["run_job_task"]["job_id"]
        assert var == f"${{var.{key}_job}}", key
        assert bundle["variables"][f"{key}_job"]["lookup"] == {"job": f"{key}_daily"}
        # DEV jobs carry the "[dev] " name prefix
        dev = bundle["targets"]["dev"]["variables"][f"{key}_job"]
        assert dev["lookup"] == {"job": f"[dev] {key}_daily"}


def test_graph_covers_what_each_project_reads():
    """Every other project whose gold a project reads is upstream of it in the graph."""
    for name in EXPECTED:
        src = PROJECTS / name / "src"
        if name in {"governance", "retail_overview"} or not src.is_dir():
            continue  # governance reads no gold; retail_overview lives on another branch
        read = set()
        for path in src.rglob("*"):
            if path.suffix in {".sql", ".py"} and "/quality/" not in path.as_posix():
                code = re.sub(r"(--|#)[^\n]*", "", path.read_text(encoding="utf-8"))
                for match in OWNER.finditer(code):
                    read.add("crm" if match.group(2) else match.group(1))
        read.discard(name)
        missing = read - _upstream(EXPECTED, name)
        assert not missing, f"{name} reads {sorted(missing)} but does not run after it"


def test_retail_overview_runs_after_every_domain_and_governance_last():
    domains = set(EXPECTED) - {"retail_overview", "governance"}
    assert domains <= _upstream(EXPECTED, "retail_overview")
    assert _upstream(EXPECTED, "governance") == domains | {"retail_overview"}


def test_governance_runs_even_if_a_domain_failed(job):
    assert _tasks(job)["governance"]["run_if"] == "ALL_DONE"
    assert "run_if" not in _tasks(job)["finance"]


def test_at_most_two_project_jobs_run_at_once():
    """Free Edition allows 5 concurrent tasks per account and a project job runs up to 2."""
    depth: dict[str, int] = {}
    for key in EXPECTED:
        depth[key] = len(_upstream(EXPECTED, key))
    waves: dict[int, int] = {}
    # earliest start wave = longest path from a root
    level: dict[str, int] = {}

    def lvl(key):
        if key not in level:
            level[key] = 1 + max((lvl(d) for d in EXPECTED[key]), default=-1)
        return level[key]

    for key in EXPECTED:
        waves[lvl(key)] = waves.get(lvl(key), 0) + 1
    assert max(waves.values()) <= 2, waves


def test_full_refresh_is_passed_to_the_jobs_that_ingest(job):
    assert job["parameters"] == [{"name": "full_refresh", "default": "false"}]
    for key, task in _tasks(job).items():
        params = task["run_job_task"].get("job_parameters")
        if key in {"governance", "retail_overview"}:
            assert params is None, key  # no ingest; they have no such job parameter
        else:
            assert params == {"full_refresh": "{{job.parameters.full_refresh}}"}, key
            project = PROJECTS / key
            (daily,) = project_jobs(project).values()
            assert "full_refresh" in {p["name"] for p in daily["parameters"]}


def test_schedule_is_prod_only_and_the_project_schedules_are_paused(bundle, job):
    assert job["schedule"] == {"quartz_cron_expression": "0 45 5 * * ?", "timezone_id": "UTC"}
    assert bundle["targets"]["dev"]["presets"]["trigger_pause_status"] == "PAUSED"
    assert "pause_status" not in job["schedule"]
    assert job["max_concurrent_runs"] == 1
    for name in EXPECTED:
        if (PROJECTS / name / "resources" / "__init__.py").is_file():
            (daily,) = project_jobs(PROJECTS / name, "prod").values()
            assert daily["schedule"]["pause_status"] == "PAUSED", name
    governance = yaml.safe_load(
        (PROJECTS / "governance" / "resources" / "job.yml").read_text(encoding="utf-8")
    )
    assert governance["resources"]["jobs"]["governance_daily"]["schedule"]["pause_status"] == (
        "PAUSED"
    )


def test_failures_email_the_deployer_in_prod_only(bundle):
    prod_job = bundle["targets"]["prod"]["resources"]["jobs"]["retail_daily"]
    assert prod_job["email_notifications"]["on_failure"] == ["${workspace.current_user.userName}"]
    assert "resources" not in bundle["targets"]["dev"]
