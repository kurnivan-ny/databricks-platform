"""scripts/bundle.sh picks the credentials of the target's workspace (DEV and PROD differ)."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="bash not available")

FAKE_CLI = (
    '#!/usr/bin/env bash\necho "profile=${DATABRICKS_CONFIG_PROFILE:-} host=${DATABRICKS_HOST:-}"\n'
)


def whoami(tmp_path, target, **env):
    cli = tmp_path / "databricks"
    cli.write_text(FAKE_CLI, encoding="utf-8", newline="\n")
    cli.chmod(0o755)
    clean = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("DATABRICKS_") and k not in ("CI", "ALLOW_LOCAL_PROD")
    }
    clean["PATH"] = f"{tmp_path.as_posix()}{os.pathsep}{clean['PATH']}"
    result = subprocess.run(
        [BASH, "scripts/bundle.sh", "core", target, "whoami"],
        cwd=REPO,
        capture_output=True,
        text=True,
        env={**clean, "ALLOW_LOCAL_PROD": "1", **env},
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip().splitlines()[-1]


def test_dev_and_prod_use_their_own_profiles(tmp_path):
    assert whoami(tmp_path, "dev") == "profile=dev host="
    assert whoami(tmp_path, "prod") == "profile=free-edition host="


def test_profile_names_are_overridable_and_the_target_wins_over_an_exported_profile(tmp_path):
    env = {
        "DATABRICKS_DEV_PROFILE": "d",
        "DATABRICKS_PROD_PROFILE": "p",
        "DATABRICKS_CONFIG_PROFILE": "other",
    }
    assert whoami(tmp_path, "dev", **env) == "profile=d host="
    assert whoami(tmp_path, "prod", **env) == "profile=p host="


def test_ci_credentials_from_the_environment_are_left_alone(tmp_path):
    line = whoami(tmp_path, "dev", DATABRICKS_HOST="https://example.invalid")
    assert line == "profile= host=https://example.invalid"
