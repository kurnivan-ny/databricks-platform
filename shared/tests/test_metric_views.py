import pytest
import yaml
from platform_common.metric_views import (
    create_statement,
    dimension_names,
    load_definitions,
    measure_items,
    measure_names,
    validate_spec,
)

VALID = {
    "version": 1.1,  # YAML parses 1.1 as a float
    "source": "dev.gold.t",
    "dimensions": [{"name": "month", "expr": "month"}],
    "measures": [
        {"name": "net_sales", "expr": "SUM(net_sales)"},
        {"name": "transactions", "expr": "SUM(transactions)"},
        {"name": "atv", "expr": "MEASURE(net_sales) / NULLIF(MEASURE(`transactions`), 0)"},
    ],
}


def test_valid_spec_has_no_problems():
    assert validate_spec(VALID) == []
    assert dimension_names(VALID) == {"month"}
    assert measure_names(VALID) == {"net_sales", "transactions", "atv"}


def test_measure_referenced_before_definition_is_reported():
    spec = dict(VALID, measures=list(reversed(VALID["measures"])))
    assert any("before it is defined" in p for p in validate_spec(spec))


def test_other_problems_are_reported():
    spec = {
        "version": "9.9",
        "source": "",
        "dimensions": [{"name": "m", "expr": "MEASURE(x)"}, {"name": "m", "expr": "m"}],
        "measures": [{"name": "x", "expr": ""}],
    }
    problems = " | ".join(validate_spec(spec))
    for fragment in ("version", "source", "must not use MEASURE", "duplicate name", "no expr"):
        assert fragment in problems


def test_create_statement_renders_and_wraps(tmp_path):
    (tmp_path / "my_view.yaml").write_text("version: 1.1\nsource: ${catalog}.${gold_schema}.t\n")
    (definition,) = load_definitions(tmp_path)
    sql = create_statement(definition, "dev", "gold", {"catalog": "dev", "gold_schema": "gold"})
    assert sql.startswith(
        "CREATE OR REPLACE VIEW `dev`.`gold`.`my_view`\nWITH METRICS\nLANGUAGE YAML\nAS $$"
    )
    assert "source: dev.gold.t" in sql
    assert sql.endswith("\n$$")


def test_create_statement_rejects_dollar_quote(tmp_path):
    (tmp_path / "v.yaml").write_text("comment: $$ nope\n")
    (definition,) = load_definitions(tmp_path)
    with pytest.raises(ValueError):
        create_statement(definition, "dev", "gold", {})


def test_view_name_must_be_identifier(tmp_path):
    (tmp_path / "bad-name.yaml").write_text("version: 1.1\n")
    with pytest.raises(ValueError):
        load_definitions(tmp_path)


# --------------------------------------------------------------------------- compare


def _measures(*items):
    return {"version": 1.1, "source": "dev.gold.t", "measures": list(items)}


def test_compare_generates_py_and_changes_after_the_base():
    spec = _measures(
        {"name": "net_sales", "expr": "SUM(net_sales)", "compare": "yoy", "display_name": "Net"},
        {"name": "cogs", "expr": "SUM(cogs)", "compare": "py"},
        {
            "name": "margin_pct",
            "expr": "(MEASURE(net_sales) - MEASURE(cogs)) / NULLIF(MEASURE(net_sales), 0)",
            "compare": "yoy_pts",
            "display_name": "Margin (pct)",
        },
    )
    items = measure_items(spec)
    by = {m["name"]: m for m in items}
    assert [m["name"] for m in items] == [
        "net_sales",
        "net_sales_py",
        "net_sales_yoy",
        "cogs",
        "cogs_py",
        "margin_pct",
        "margin_pct_py",
        "margin_pct_yoy_pts",
    ]
    assert by["net_sales_py"]["expr"] == "SUM(net_sales_py)"
    assert by["net_sales_yoy"]["expr"] == (
        "MEASURE(net_sales) / NULLIF(MEASURE(net_sales_py), 0) - 1"
    )
    assert by["margin_pct_py"]["expr"] == (
        "(MEASURE(net_sales_py) - MEASURE(cogs_py)) / NULLIF(MEASURE(net_sales_py), 0)"
    )
    assert by["margin_pct_yoy_pts"]["expr"] == "MEASURE(margin_pct) - MEASURE(margin_pct_py)"
    assert by["net_sales_py"]["display_name"] == "Net LY"
    assert by["margin_pct_py"]["display_name"] == "Margin LY (pct)"
    assert "compare" not in by["net_sales"]
    assert validate_spec(spec) == []


def test_py_expr_overrides_and_is_required_when_not_derivable():
    filtered = {"name": "latest", "expr": "SUM(x) FILTER (WHERE is_latest)", "compare": "py"}
    assert "cannot derive" in " ".join(validate_spec(_measures(filtered)))
    ok = dict(filtered, py_expr="SUM(x_py) FILTER (WHERE is_latest)")
    exprs = {m["name"]: m["expr"] for m in measure_items(_measures(ok))}
    assert exprs["latest_py"] == "SUM(x_py) FILTER (WHERE is_latest)"


def test_measure_refs_need_a_last_year_and_compare_must_be_known():
    base = {"name": "a", "expr": "SUM(a)"}
    ratio = {"name": "r", "expr": "MEASURE(a) / 2", "compare": "yoy"}
    assert "no last-year measure" in " ".join(validate_spec(_measures(base, ratio)))
    bad = {"name": "a", "expr": "SUM(a)", "compare": "mom"}
    assert "compare must be one of" in " ".join(validate_spec(_measures(bad)))


def test_load_definitions_expands_only_views_that_use_compare(tmp_path):
    (tmp_path / "plain.yaml").write_text("# keep me\nversion: 1.1\nsource: s\n")
    (tmp_path / "kpis.yaml").write_text(
        "version: 1.1\nsource: ${catalog}.${gold_schema}.t\nmeasures:\n"
        "  - name: units\n    expr: SUM(units)\n    compare: yoy\n"
    )
    by = {d.name: d.yaml_text for d in load_definitions(tmp_path)}
    assert by["plain"].startswith("# keep me")
    spec = yaml.safe_load(by["kpis"])
    assert [m["name"] for m in spec["measures"]] == ["units", "units_py", "units_yoy"]
    assert "compare" not in by["kpis"]
    assert spec["source"] == "${catalog}.${gold_schema}.t"


def test_expanded_yaml_keeps_the_join_on_key():
    import yaml
    from platform_common.metric_views import expand_yaml

    text = """version: 1.1
source: cat.gold.fct
joins:
  - name: store
    source: cat.gold.dim_store
    on: source.store_id = store.store_id
    joins:
      - name: region
        source: cat.gold.dim_region
        on: store.region_id = region.region_id
dimensions:
  - {name: month, expr: month}
measures:
  - {name: net_sales, expr: SUM(net_sales), compare: py}
"""
    out = expand_yaml(text)
    assert "true:" not in out
    join = yaml.safe_load(out.replace("on:", "'on':"))["joins"][0]
    assert join["on"] == "source.store_id = store.store_id"
    assert join["joins"][0]["on"] == "store.region_id = region.region_id"
