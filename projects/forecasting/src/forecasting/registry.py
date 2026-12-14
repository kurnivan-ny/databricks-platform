"""MLflow tracking and the Unity Catalog model registry (``databricks-uc``).

Every function takes the ``mlflow`` module as an argument (default: the real one, imported
lazily), so the logic is unit tested with a fake. The registry is the one part that may be
unavailable on Free Edition: callers treat a failure as "no champion" and the job falls back
to the seasonal-naive benchmark (see projects/forecasting/README.md).

Model name: ``<catalog>.<gold_schema>.<model>``; the promoted version carries the alias
``champion``. Scoring always loads ``models:/<name>@champion``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from posixpath import dirname
from typing import Any

REGISTRY_URI = "databricks-uc"
ARTIFACT_PATH = "model"


class RegistryUnavailable(RuntimeError):
    """The tracking server or the Unity Catalog registry could not be used."""


@dataclass(frozen=True)
class Registered:
    version: str
    promoted: bool
    run_id: str


def full_name(catalog: str, schema: str, model: str) -> str:
    return f"{catalog}.{schema}.{model}"


def _mlflow(mlflow: Any | None) -> Any:
    if mlflow is not None:
        return mlflow
    import mlflow as real

    return real


def _workspace_mkdirs(path: str) -> None:
    from databricks.sdk import WorkspaceClient

    WorkspaceClient().workspace.mkdirs(path)


def setup(
    experiment: str,
    mlflow: Any | None = None,
    mkdirs: Callable[[str], None] | None = None,
) -> Any:
    """Point MLflow at the UC registry and the project's experiment.

    ``set_experiment`` does not create missing workspace folders, so the experiment's parent
    folder (e.g. ``/Shared/databricks-platform/dev``) is created first; mkdirs is idempotent.
    """
    mlflow = _mlflow(mlflow)
    mkdirs = mkdirs or _workspace_mkdirs
    try:
        mlflow.set_registry_uri(REGISTRY_URI)
        mkdirs(dirname(experiment))
        mlflow.set_experiment(experiment)
    except Exception as exc:
        raise RegistryUnavailable(f"cannot set up MLflow: {exc}") from exc
    return mlflow


def champion_version(name: str, alias: str, mlflow: Any | None = None) -> str | None:
    """Version number the alias points to, or None (no champion, or registry unavailable)."""
    mlflow = _mlflow(mlflow)
    try:
        mlflow.set_registry_uri(REGISTRY_URI)
        return str(mlflow.MlflowClient().get_model_version_by_alias(name, alias).version)
    except Exception:
        return None


def load_champion(name: str, alias: str, mlflow: Any | None = None) -> tuple[Any, str] | None:
    """(model, version) of the champion, or None when there is none or it cannot be loaded."""
    mlflow = _mlflow(mlflow)
    version = champion_version(name, alias, mlflow)
    if version is None:
        return None
    try:
        return mlflow.sklearn.load_model(f"models:/{name}@{alias}"), version
    except Exception:
        return None


def register_model(
    model: Any,
    name: str,
    alias: str,
    sample: Any,
    metrics: dict[str, float],
    params: dict[str, Any],
    promote: bool,
    mlflow: Any | None = None,
) -> Registered:
    """Log the run, register a new model version and (if ``promote``) move the alias to it.

    ``sample``: a few feature rows, to record the model signature (Unity Catalog requires one).
    """
    mlflow = _mlflow(mlflow)
    try:
        mlflow.set_registry_uri(REGISTRY_URI)
        with mlflow.start_run() as run:
            mlflow.log_params({k: str(v) for k, v in params.items()})
            mlflow.log_metrics({k: float(v) for k, v in metrics.items() if v == v})
            signature = mlflow.models.infer_signature(sample, model.predict(sample))
            mlflow.sklearn.log_model(
                model,
                artifact_path=ARTIFACT_PATH,
                signature=signature,
                registered_model_name=name,
            )
            run_id = run.info.run_id
        client = mlflow.MlflowClient()
        versions = client.search_model_versions(f"name='{name}'")
        version = str(max(int(v.version) for v in versions if v.run_id == run_id))
        if promote:
            client.set_registered_model_alias(name, alias, version)
        return Registered(version=version, promoted=promote, run_id=run_id)
    except Exception as exc:
        raise RegistryUnavailable(f"cannot register {name}: {exc}") from exc
