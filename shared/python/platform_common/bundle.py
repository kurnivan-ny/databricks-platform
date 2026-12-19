"""The daily job of every domain bundle, defined once (Databricks Asset Bundles in Python).

A project's ``resources/__init__.py`` calls :func:`daily_job_resources` with what differs
per project (name, description, standalone cron); everything else is shared:

    ingest_neon -> build_silver -> dq_silver (gate) -> build_gold
                -> data_quality + publish_metric_views -> quality_checks (optional)

Only the bundle tooling imports this module (``databricks bundle validate|deploy`` runs it
locally or in CI); jobs on Databricks never do, so ``databricks-bundles`` is a dev
dependency only.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Callable
from pathlib import Path

from databricks.bundles.core import Bundle, Resources
from databricks.bundles.jobs import Job

DQX_VERSION = "0.17.0"
ENTRYPOINT = "src/jobs/entrypoint.py"
FILES_ROOT = "--files-root=${workspace.file_path}"

# Schema flags per command, in the order the tasks pass them today.
_LAYER_SCHEMAS = [
    "--catalog=${var.catalog}",
    "--bronze-schema=${var.bronze_schema}",
    "--silver-schema=${var.silver_schema}",
    "--gold-schema=${var.gold_schema}",
]


def _task(
    key: str, params: list[str], after: str | None, environment: str = "default"
) -> dict[str, object]:
    task: dict[str, object] = {
        "task_key": key,
        "environment_key": environment,
        "spark_python_task": {"python_file": ENTRYPOINT, "parameters": [*params, FILES_ROOT]},
    }
    if after:
        task["depends_on"] = [{"task_key": after}]
    return task


def daily_tasks(quality_checks: bool = True) -> list[dict[str, object]]:
    """The task graph shared by every domain job."""
    run_id = "--job-run-id={{job.run_id}}"
    ops = "--ops-schema=${var.ops_schema}"
    tasks = [
        _task(
            "ingest_neon",
            [
                "ingest",
                "--catalog=${var.catalog}",
                "--bronze-schema=${var.bronze_schema}",
                ops,
                "--secret-scope=${var.neon_secret_scope}",
                "--snapshot-from=${var.bronze_snapshot_from}",
                "--refresh-snapshot={{job.parameters.refresh_bronze_snapshot}}",
                "--full-refresh={{job.parameters.full_refresh}}",
                run_id,
            ],
            None,
        ),
        _task("build_silver", ["build-tables", "--layers=silver", *_LAYER_SCHEMAS], "ingest_neon"),
        # Quality gate: an enforced silver rule that fails stops the job before gold.
        _task(
            "dq_silver",
            ["data-quality", "--layers=bronze,silver", *_LAYER_SCHEMAS, ops, run_id],
            "build_silver",
            "dqx",
        ),
        _task("build_gold", ["build-tables", "--layers=gold", *_LAYER_SCHEMAS], "dq_silver"),
        _task(
            "data_quality",
            ["data-quality", "--layers=gold", *_LAYER_SCHEMAS, ops, run_id],
            "build_gold",
            "dqx",
        ),
        _task(
            "publish_metric_views",
            [
                "publish-metric-views",
                "--catalog=${var.catalog}",
                "--gold-schema=${var.gold_schema}",
                "--semantic-schema=${var.semantic_schema}",
            ],
            "build_gold",
        ),
    ]
    if quality_checks:
        tasks.append(
            _task(
                "quality_checks",
                [
                    "quality-checks",
                    "--catalog=${var.catalog}",
                    "--silver-schema=${var.silver_schema}",
                    "--gold-schema=${var.gold_schema}",
                ],
                "publish_metric_views",
            )
        )
    return tasks


def daily_job(
    project: str,
    *,
    description: str,
    cron: str,
    target: str,
    quality_checks: bool = True,
) -> Job:
    """The ``<project>_daily`` job: same tasks, environments and parameters everywhere."""
    job: dict[str, object] = {
        "name": f"${{var.name_prefix}}{project}_daily",
        "description": description,
        "max_concurrent_runs": 1,
        # DEV only: true re-clones the frozen bronze from PROD (prod_share).
        # full_refresh: true reloads every bronze table from the source (after a re-seed).
        "parameters": [
            {"name": "refresh_bronze_snapshot", "default": "false"},
            {"name": "full_refresh", "default": "false"},
        ],
        # PROD runs through the orchestrator job retail_daily (projects/orchestration), which
        # runs the project jobs in dependency order. The standalone cron stays as the time
        # the job used to run (and as a fallback) but is PAUSED in every environment:
        # unpausing it in the UI would run the job twice.
        "schedule": {
            "quartz_cron_expression": cron,
            "timezone_id": "UTC",
            "pause_status": "PAUSED",
        },
        "environments": [
            {"environment_key": "default", "spec": {"environment_version": "4"}},
            # Only the DQ tasks need DQX; the others start without the install.
            {
                "environment_key": "dqx",
                "spec": {
                    "environment_version": "4",
                    "dependencies": [f"databricks-labs-dqx=={DQX_VERSION}"],
                },
            },
        ],
        "tasks": daily_tasks(quality_checks),
    }
    if target == "prod":
        # Failures email the deploying user (no address in the public repository).
        job["email_notifications"] = {"on_failure": ["${workspace.current_user.userName}"]}
    return Job.from_dict(job)


def daily_job_resources(
    project: str, *, description: str, cron: str, quality_checks: bool = True
) -> Callable[[Bundle], Resources]:
    """A ``load_resources`` function for ``python.resources`` in ``databricks.yml``."""

    def load_resources(bundle: Bundle) -> Resources:
        resources = Resources()
        resources.add_job(
            f"{project}_daily",
            daily_job(
                project,
                description=description,
                cron=cron,
                target=bundle.target,
                quality_checks=quality_checks,
            ),
        )
        return resources

    return load_resources


def project_jobs(project_dir: Path, target: str = "dev") -> dict[str, dict[str, object]]:
    """The Python-defined jobs of a project bundle, as plain dicts (for tests and scripts).

    Empty when the project has no ``resources/__init__.py``.
    """
    init = Path(project_dir) / "resources" / "__init__.py"
    if not init.is_file():
        return {}
    spec = importlib.util.spec_from_file_location(f"{Path(project_dir).name}_resources", init)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    resources = module.load_resources(Bundle(target=target))
    return {key: job.as_dict() for key, job in resources.jobs.items()}
