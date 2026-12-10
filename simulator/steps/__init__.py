"""The 12 steps of one simulated business day, in the order of docs/data-contracts.md section 3.

Each step is a function ``run(ctx: DayContext) -> None`` that writes rows through
``ctx.out`` and hands data to later steps through ``ctx.data`` / ``ctx.world``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from simulator.model import DayContext
from simulator.steps import (
    s01_master,
    s02_merch,
    s03_traffic,
    s04_sales,
    s05_crm,
    s06_stock,
    s07_replenish,
    s08_dc_outbound,
    s09_fulfilment,
    s10_dc_inbound,
    s11_labour,
    s12_finance,
)


@dataclass(frozen=True)
class Step:
    number: int
    name: str
    run: Callable[[DayContext], None]


STEPS: tuple[Step, ...] = (
    Step(1, "calendar and master data", s01_master.run),
    Step(2, "prices, promotions, assortment", s02_merch.run),
    Step(3, "visitors, web sessions, members", s03_traffic.run),
    Step(4, "sales (capped by stock)", s04_sales.run),
    Step(5, "loyalty, campaigns, service tickets", s05_crm.run),
    Step(6, "stock movements and counts", s06_stock.run),
    Step(7, "replenishment (stub)", s07_replenish.run),
    Step(8, "DC outbound (part B)", s08_dc_outbound.run),
    Step(9, "online fulfilment (part B)", s09_fulfilment.run),
    Step(10, "DC inbound (part B)", s10_dc_inbound.run),
    Step(11, "staff shifts and attendance", s11_labour.run),
    Step(12, "month end finance", s12_finance.run),
)
