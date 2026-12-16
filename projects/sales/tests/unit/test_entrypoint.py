import entrypoint
import pytest
from platform_common import job_entrypoint


def parse(*argv):
    commands = {**job_entrypoint.COMMANDS, **entrypoint.EXTRA}
    return job_entrypoint.parse_args("sales", list(argv), commands)


def test_bootstrap_locates_repo_without_files_root(project_dir):
    assert entrypoint._bootstrap(None) == project_dir


def test_bootstrap_accepts_workspace_style_root(project_dir, repo_root):
    assert entrypoint._bootstrap(str(repo_root)) == project_dir


def test_files_root_is_read_before_the_shared_code_is_importable():
    assert entrypoint._files_root(["ingest", "--files-root=/Workspace/x"]) == "/Workspace/x"
    assert entrypoint._files_root(["ingest", "--files-root", "/w"]) == "/w"
    assert entrypoint._files_root(["ingest"]) is None


def test_values_include_ops_schema_and_project():
    args = parse("ingest", "--catalog", "prod", "--secret-scope", "neon-prod")
    assert args.project == "sales"
    assert job_entrypoint.values(args) == {
        "catalog": "prod",
        "bronze_schema": "bronze",
        "silver_schema": "silver",
        "gold_schema": "gold",
        "semantic_schema": "semantic",
        "ops_schema": "ops",
    }


def test_ingest_requires_a_secret_scope(project_dir):
    args = parse("ingest", "--catalog", "dev")
    with pytest.raises(ValueError, match="secret-scope"):
        job_entrypoint.cmd_ingest(args, project_dir)


def test_sales_adds_quality_checks_to_the_shared_commands():
    assert parse("quality-checks", "--catalog=dev").command == "quality-checks"
    with pytest.raises(SystemExit):
        job_entrypoint.parse_args("other", ["quality-checks", "--catalog=dev"])


def test_ingest_flags_parse():
    args = parse(
        "ingest",
        "--catalog=dev",
        "--secret-scope=neon-prod",
        "--tables=stores, products",
        "--full-refresh",
        "--job-run-id=123",
    )
    assert args.full_refresh and args.job_run_id == "123"
    assert args.tables == "stores, products"


def test_ingest_snapshot_flags_parse():
    args = parse("ingest", "--catalog=dev", "--snapshot-from=prod_share", "--refresh-snapshot=true")
    assert args.snapshot_from == "prod_share" and args.refresh_snapshot is True
    prod = parse("ingest", "--catalog=prod", "--snapshot-from=")
    assert prod.snapshot_from == "" and prod.refresh_snapshot is False
    with pytest.raises(SystemExit):
        parse("ingest", "--catalog=dev", "--refresh-snapshot=yes")
