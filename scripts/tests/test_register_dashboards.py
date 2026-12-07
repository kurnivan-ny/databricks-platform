from register_dashboards import statements


def test_merge_registers_each_deployed_dashboard_by_project_and_key():
    create, merge = statements(
        "prod",
        "ops",
        "sales",
        {
            "sales_overview": {"id": "abc", "display_name": "Sales & Store Performance"},
            "not_deployed": {"display_name": "x"},
        },
    )
    assert create.startswith("CREATE TABLE IF NOT EXISTS `prod`.`ops`.`dashboards`")
    assert "('abc', 'Sales & Store Performance', 'sales', 'sales_overview')" in merge
    assert "not_deployed" not in merge
    assert "ON t.project = s.project AND t.resource_key = s.resource_key" in merge


def test_names_with_quotes_are_escaped_and_nothing_to_do_without_ids():
    _, merge = statements("dev", "ops", "p", {"k": {"id": "1", "display_name": "[dev] Bob's"}})
    assert r"'[dev] Bob\'s'" in merge
    assert statements("dev", "ops", "p", {"k": {"display_name": "x"}}) == []
