import pytest
from fakes import FakeSpark
from platform_common.retention import Rule, apply, delete_sql, parse_rules


def test_rules_parse_and_guard_against_tiny_retention():
    rules = parse_rules({"tables": {"dq_failures": {"column": "checked_at", "days": 30}}})
    assert rules == [Rule("dq_failures", "checked_at", 30)]
    with pytest.raises(ValueError, match="at least"):
        parse_rules({"tables": {"t": {"column": "c", "days": 1}}})
    with pytest.raises(ValueError, match="unknown keys"):
        parse_rules({"tables": {"t": {"column": "c", "days": 30, "where": "1=1"}}})
    with pytest.raises(ValueError):
        parse_rules({"tables": {"t; DROP": {"column": "c", "days": 30}}})


def test_delete_sql_is_qualified():
    sql = delete_sql("prod", "ops", Rule("dq_failures", "checked_at", 30))
    assert sql == (
        "DELETE FROM `prod`.`ops`.`dq_failures` "
        "WHERE `checked_at` < current_timestamp() - INTERVAL 30 DAYS"
    )


def test_apply_skips_missing_tables():
    spark = FakeSpark(existing={"prod.ops.dq_failures"})
    rules = [Rule("dq_failures", "checked_at", 30), Rule("nope", "c", 30)]
    deleted = apply(spark, "prod", "ops", rules, log=lambda m: None)
    assert list(deleted) == ["dq_failures"]
    assert spark.executed("DELETE FROM `prod`.`ops`.`dq_failures`")
