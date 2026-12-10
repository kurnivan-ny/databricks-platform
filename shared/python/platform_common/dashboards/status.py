"""The ``data_freshness`` and ``data_status`` datasets, read from ``semantic.data_status``.

A spec adds them to its ``datasets:`` instead of carrying its own freshness SQL::

    datasets = data_status_datasets("sales")   # [{name, display, sql}, {name, display, sql}]

The view holds the items every project has (sort_order 1-4). ``extra`` is SQL returning
more ``sort_order, item, detail`` rows for this dashboard only (coverage, schedule;
sort_order 5 and up); they are appended to ``data_status``.

Columns are those the freshness and About-page widgets already use: ``data_freshness``
(refreshed_at, refreshed_label, hours_since_refresh) and ``data_status`` (sort_order,
item, detail). ``__CATALOG__`` and ``__SEMANTIC_SCHEMA__`` are replaced when the dashboard is
rendered, like in the metric-view datasets.
"""

from __future__ import annotations

from typing import Any

from platform_common.identifiers import validate_identifier

VIEW = "__CATALOG__.__SEMANTIC_SCHEMA__.data_status"


FIRST_EXTRA_ROW = 5


def data_status_datasets(project: str, extra: str | None = None) -> list[dict[str, Any]]:
    validate_identifier(project)
    status = f"SELECT sort_order, item, detail\nFROM {VIEW}\nWHERE project = '{project}'\n"
    if extra:
        rows = extra.strip().rstrip(";")
        status = (
            f"WITH generic AS (\n{status}),\nextra AS (\n{rows}\n)\n"
            "SELECT sort_order, item, detail FROM generic\n"
            "UNION ALL\n"
            f"SELECT sort_order, item, detail FROM extra WHERE sort_order >= {FIRST_EXTRA_ROW}\n"
        )
    return [
        {
            "name": "data_freshness",
            "display": "Data freshness",
            "sql": (
                "SELECT\n"
                "  refreshed_at,\n"
                "  concat(date_format(refreshed_at, 'd MMM yyyy, HH:mm'), ' UTC')"
                " AS refreshed_label,\n"
                "  ROUND((unix_timestamp(current_timestamp())"
                " - unix_timestamp(refreshed_at)) / 3600, 1) AS hours_since_refresh\n"
                f"FROM {VIEW}\n"
                f"WHERE project = '{project}' AND sort_order = 1\n"
            ),
        },
        {
            "name": "data_status",
            "display": "Data status",
            "sql": status + "ORDER BY sort_order\n",
        },
    ]
