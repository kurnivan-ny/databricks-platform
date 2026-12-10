from fakes import FakeSpark
from platform_common.ops_log import OpsLog


def test_watermarks_are_kept_per_source_and_target_table():
    """Two targets loading the same source table (sales -> core move) keep separate
    watermarks; a new target therefore starts with a full load."""
    spark = FakeSpark()
    ops = OpsLog(spark, "prod", "ops")
    ops.get_watermark("neon_pos", "products", "`prod`.`bronze`.`core_pos_products`")
    ops.set_watermark(
        "neon_pos", "products", "`prod`.`bronze`.`core_pos_products`", "updated_at", "x", "r1"
    )
    select, merge = spark.statements[-2:]
    assert "target_table = '`prod`.`bronze`.`core_pos_products`'" in select
    assert "AND t.target_table = s.target_table" in merge
