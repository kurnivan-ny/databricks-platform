from reconcile_metric_views import (
    auto_pairs,
    common_groupings,
    compare,
    grouped_sql,
    parse_pairs,
    reconcile_pair,
    split_columns,
    values_match,
)

DESCRIBE = [
    ("month", "date", None, "{}"),
    ("region", "string", None, "{}"),
    ("net_sales", "decimal(38,2) measure", None, "{}"),
    ("atv", "double measure", None, "{}"),
    ("", "", "", ""),
    ("# Detailed Table Information", "", "", ""),
    ("Type", "METRIC_VIEW", "", ""),
]


def test_describe_rows_split_into_dimensions_and_measures():
    assert split_columns(DESCRIBE) == (["month", "region"], ["net_sales", "atv"])


def test_groupings_need_the_dimension_in_both_views():
    assert common_groupings(["month", "region"], ["month", "region", "store_name"]) == [
        ("month",),
        ("month", "region"),
    ]
    assert common_groupings(["region"], ["region"]) == []


def test_values_match_within_relative_tolerance():
    assert values_match("1000000.00", "1000000.4")
    assert not values_match("1000000.00", "1000002")
    assert values_match(None, None) and not values_match(None, "0")
    assert values_match("0", "0.0")


def test_compare_reports_value_and_missing_row_differences():
    old = [("2026-01-01", "1", "2"), ("2026-02-01", "5", "6")]
    new = [("2026-01-01", "1", "2.5"), ("2026-03-01", "1", "1")]
    problems = compare(old, new, 1, ["a", "b"])
    assert "('2026-02-01',): only in OLD" in problems
    assert "('2026-03-01',): only in NEW" in problems
    assert any("b old=2 new=2.5" in p for p in problems)
    assert compare(old, old, 1, ["a", "b"]) == []


def test_sql_and_pairs():
    assert grouped_sql("dev.gold.v", ("month", "region"), ["a"]) == (
        "SELECT `month`, `region`, MEASURE(`a`) AS `a` FROM dev.gold.v GROUP BY ALL"
    )
    assert parse_pairs(["a.b.c=d.e.c"]) == [("a.b.c", "d.e.c")]


def _warehouse(new_value):
    """A fake warehouse: both views have month and region; NEW's atv is ``new_value``."""

    def run(sql):
        if sql.startswith("DESCRIBE"):
            return DESCRIBE
        atv = new_value if "semantic" in sql else "2"
        key = ("2026-01-01", "N") if "`region`" in sql else ("2026-01-01",)
        return [(*key, "10", atv)]

    return run


def test_reconcile_pair_passes_within_tolerance():
    log: list[str] = []
    run = _warehouse("2.0000001")
    assert reconcile_pair("dev.gold.v", "dev.semantic.v", run, log=log.append) == 0
    assert [line[:6] for line in log] == ["[PASS]", "[PASS]"]


def test_reconcile_pair_fails_on_different_values():
    log: list[str] = []
    run = _warehouse("3")
    assert reconcile_pair("dev.gold.v", "dev.semantic.v", run, log=log.append) == 2
    assert any(line.startswith("[FAIL]") for line in log)
    assert any("atv old=2 new=3" in line for line in log)


def test_auto_pairs_use_the_names_in_both_schemas():
    tables = {"dev.gold": ["a", "b", "t1"], "dev.semantic": ["a", "b"]}

    def run(sql):
        return [("s", n, False) for n in tables[sql.rsplit(" ", 1)[1]]]

    assert auto_pairs("dev", "gold", "semantic", run) == [
        ("dev.gold.a", "dev.semantic.a"),
        ("dev.gold.b", "dev.semantic.b"),
    ]
