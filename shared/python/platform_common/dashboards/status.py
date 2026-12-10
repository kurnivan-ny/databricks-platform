"""The ``data_freshness`` and ``data_status`` datasets, read from ``ops.data_status``.

A spec adds them to its ``datasets:`` instead of carrying its own freshness SQL::

    datasets = data_status_datasets("sales")   # [{name, display, sql}, {name, display, sql}]

Columns are those the freshness and About-page widgets already use: ``data_freshness``
(refreshed_at, refreshed_label, hours_since_refresh) and ``data_status`` (sort_order,
item, detail). ``__CATALOG__`` is replaced with the target catalog when the dashboard is
rendered, like in the metric-view datasets.
"""

from __future__ import annotations

from typing import Any

from platform_common.identifiers import validate_identifier

VIEW = "__CATALOG__.ops.data_status"


def data_status_datasets(project: str) -> list[dict[str, Any]]:
    validate_identifier(project)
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
            "sql": (
                "SELECT sort_order, item, detail\n"
                f"FROM {VIEW}\n"
                f"WHERE project = '{project}'\n"
                "ORDER BY sort_order\n"
            ),
        },
    ]
