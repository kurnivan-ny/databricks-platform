#!/usr/bin/env bash
# CI-agnostic wrapper around the Databricks CLI for ONE project bundle.
# GitHub Actions, GitLab CI and local shells all call this same script.
#
#   scripts/bundle.sh <project> <dev|prod> <command> [args]
#
# Commands
#   validate                 render dashboards, then `bundle validate`
#   deploy                   render dashboards, then `bundle deploy` (no auto-approve:
#                            destructive changes stop the deploy for a human to review),
#                            then record the dashboards in <catalog>.ops.dashboards
#   run                      run the project's main job (default <project>_daily; RUN_JOB overrides;
#                            skipped when the bundle has no such job, e.g. platform_ops)
#   verify                   execute every deployed dashboard widget query, then the
#                            project's own checks (projects/<project>/verify.py) if any
#   summary                  `bundle summary`
#   whoami                   `databricks current-user me`: which workspace this target talks to
#   capture-dashboard <key>  pull a dashboard edited in the UI back into its template (dev only)
#   destroy                  `bundle destroy` (refused for prod unless ALLOW_PROD_DESTROY=1)
#
# Auth: DEV and PROD are separate Databricks workspaces.
#   CI     DATABRICKS_HOST + DATABRICKS_TOKEN (the workflow passes the DEV_ or the PROD secrets)
#   local  a CLI profile per target: dev -> $DATABRICKS_DEV_PROFILE (default "dev"),
#          prod -> $DATABRICKS_PROD_PROFILE (default "free-edition"). A profile exported
#          as DATABRICKS_CONFIG_PROFILE is ignored: the target decides.
# Every helper script is started from here, so it inherits the same credentials.
# Nothing is hard-coded in the repo (hosts and tokens live in ~/.databrickscfg / CI secrets).
set -euo pipefail

usage() { sed -n '2,27p' "$0" >&2; exit 2; }
die() { echo "error: $*" >&2; exit 1; }

[[ $# -ge 3 ]] || usage
project="$1" target="$2" command="$3"
shift 3

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
project_dir="$ROOT/projects/$project"
PY="${PYTHON:-python}"

[[ "$project" =~ ^[a-z][a-z0-9_]*$ ]] || die "invalid project name '$project'"
[[ -f "$project_dir/databricks.yml" ]] || die "no bundle at projects/$project"
[[ "$target" == "dev" || "$target" == "prod" ]] || die "target must be dev or prod"
command -v databricks >/dev/null || die "Databricks CLI not found (scripts/install_databricks_cli.sh)"

if [[ "$target" == "prod" && "${CI:-}" != "true" && "${ALLOW_LOCAL_PROD:-}" != "1" ]]; then
  die "prod is deployed by CI only (set ALLOW_LOCAL_PROD=1 to override deliberately)"
fi

if [[ -z "${DATABRICKS_HOST:-}" ]]; then
  if [[ "$target" == "dev" ]]; then
    export DATABRICKS_CONFIG_PROFILE="${DATABRICKS_DEV_PROFILE:-dev}"
  else
    export DATABRICKS_CONFIG_PROFILE="${DATABRICKS_PROD_PROFILE:-free-edition}"
  fi
fi

render() { "$PY" "$ROOT/scripts/render_dashboards.py" render --project-dir "$project_dir" --target "$target"; }

cd "$project_dir"
echo "==> $project/$target: $command"
case "$command" in
  validate)
    render
    databricks bundle validate -t "$target"
    ;;
  deploy)
    render
    databricks bundle deploy -t "$target"
    "$PY" "$ROOT/scripts/register_dashboards.py" --project-dir "$project_dir" --target "$target"
    ;;
  run)
    job="${RUN_JOB:-${project}_daily}"
    # A project with a weekly job and no daily one (forecasting) runs <project>_weekly.
    if [[ -z "${RUN_JOB:-}" ]] && ! grep -qs "^    ${job}:" resources/*.yml &&
       ! grep -qs "daily_job_resources(" resources/__init__.py &&
       grep -qs "^    ${project}_weekly:" resources/*.yml; then
      job="${project}_weekly"
    fi
    # A job is declared in YAML (resources/*.yml) or by the shared Python factory
    # (resources/__init__.py -> platform_common.bundle.daily_job_resources: <project>_daily).
    if ! grep -qs "^    ${job}:" resources/*.yml &&
       ! { [[ "$job" == "${project}_daily" ]] && grep -qs "daily_job_resources(" resources/__init__.py; }; then
      echo "no job '${job}' in this bundle; nothing to run"
      exit 0
    fi
    databricks bundle run -t "$target" "$job"
    ;;
  verify)
    "$PY" "$ROOT/scripts/verify_dashboards.py" --project-dir "$project_dir" --target "$target"
    if [[ -f "$project_dir/verify.py" ]]; then
      PYTHONPATH="$ROOT/scripts:$ROOT/shared/python${PYTHONPATH:+:$PYTHONPATH}" \
        "$PY" "$project_dir/verify.py" --project-dir "$project_dir" --target "$target"
    fi
    ;;
  summary)
    render
    databricks bundle summary -t "$target"
    ;;
  whoami)
    databricks current-user me
    ;;
  capture-dashboard)
    [[ $# -eq 1 ]] || die "usage: capture-dashboard <dashboard resource key>"
    [[ "$target" == "dev" ]] || die "edit and capture dashboards in dev only"
    render
    databricks bundle generate dashboard --resource "$1" -t "$target" --force
    "$PY" "$ROOT/scripts/render_dashboards.py" capture --project-dir "$project_dir" --target "$target"
    ;;
  destroy)
    if [[ "$target" == "prod" && "${ALLOW_PROD_DESTROY:-}" != "1" ]]; then
      die "refusing to destroy prod (set ALLOW_PROD_DESTROY=1 if you really mean it)"
    fi
    render
    databricks bundle destroy -t "$target"
    ;;
  *)
    usage
    ;;
esac
