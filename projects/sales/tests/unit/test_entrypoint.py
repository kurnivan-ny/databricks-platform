import entrypoint
import pytest


def test_bootstrap_locates_repo_without_files_root(project_dir):
    assert entrypoint._bootstrap(None) == project_dir


def test_bootstrap_accepts_workspace_style_root(project_dir, repo_root):
    assert entrypoint._bootstrap(str(repo_root)) == project_dir


def test_values_include_ops_schema():
    args = entrypoint.parse_args(["ingest", "--catalog", "prod", "--secret-scope", "neon-prod"])
    assert entrypoint._values(args) == {
        "catalog": "prod",
        "bronze_schema": "bronze",
        "silver_schema": "silver",
        "gold_schema": "gold",
        "ops_schema": "ops",
    }


def test_ingest_requires_a_secret_scope(project_dir):
    args = entrypoint.parse_args(["ingest", "--catalog", "dev"])
    with pytest.raises(ValueError, match="secret-scope"):
        entrypoint.cmd_ingest(args, project_dir)


def test_ingest_flags_parse():
    args = entrypoint.parse_args(
        [
            "ingest",
            "--catalog=dev",
            "--secret-scope=neon-prod",
            "--tables=stores, products",
            "--full-refresh",
            "--job-run-id=123",
        ]
    )
    assert args.full_refresh and args.job_run_id == "123"
    assert args.tables == "stores, products"


def test_ingest_snapshot_flags_parse():
    args = entrypoint.parse_args(
        ["ingest", "--catalog=dev", "--snapshot-from=prod", "--refresh-snapshot=true"]
    )
    assert args.snapshot_from == "prod" and args.refresh_snapshot is True
    prod = entrypoint.parse_args(["ingest", "--catalog=prod", "--snapshot-from="])
    assert prod.snapshot_from == "" and prod.refresh_snapshot is False
