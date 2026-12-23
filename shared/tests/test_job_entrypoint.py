"""The quality-check runner shared by the project entrypoints."""

import pytest
from platform_common import job_entrypoint
from platform_common.quality import Check, QualityCheckError, expect_zero


class FakeSpark:
    """Returns 0 for the statement "good" and 3 for any other."""

    def sql(self, sql):
        value = 0 if sql == "good" else 3
        return type("Frame", (), {"collect": lambda _: [(value,)]})()


def test_run_quality_checks_reports_every_check_and_fails_the_task(monkeypatch, capsys):
    monkeypatch.setattr(job_entrypoint, "spark_session", FakeSpark)
    good, bad = Check("good", "good", expect_zero()), Check("bad", "bad", expect_zero())
    job_entrypoint.run_quality_checks([good])
    assert "1/1 checks passed" in capsys.readouterr().out
    with pytest.raises(QualityCheckError, match="1/2 checks passed"):
        job_entrypoint.run_quality_checks([good, bad])
