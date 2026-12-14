"""Online-to-offline (phase 12): BORIS, click and collect never collected, endless aisle.

* **BORIS** (buy online, return in store): about 35 % of the returns of online orders are made at
  a store. The return is a ``RETURN`` receipt of the returning store with
  ``return_channel = 'BORIS'``, the units go back into that store's stock (not the DC). The other
  online returns go back by courier (``COURIER``) to where the order was picked. The online
  return rate does not change, BORIS only splits it.
* **Click and collect not collected**: about 4.5 % of the click and collect orders are never
  picked up. The sale is recognised at order time (the receipt exists), so at the pickup
  deadline (``PICKUP_DAYS`` after the order is ready) the whole receipt is reversed like a return
  (``return_channel = 'NOT_COLLECTED'``, refunded the way it was paid) and the picked units go
  back into the store's stock. ``scm.fulfillment_orders`` ends in status ``NOT_COLLECTED``.
* **Endless aisle**: 15-25 % of the demand a store shelf could not serve is saved when store
  staff place an online home-delivery order served from the DC (``order_origin =
  'ENDLESS_AISLE'``, with the ordering store and employee). The units are moved from
  ``inventory.lost_sales.lost_units`` to ``saved_units``, so lost + saved = the unmet demand.

Decisions are pure functions of ids, so a re-run writes the same rows.
"""

from __future__ import annotations

from simulator.sales_ext import unit_hash

BORIS_SHARE = 0.35  # of the returns of online orders
NOT_COLLECTED_RATE = 0.045  # of the click and collect orders
PICKUP_DAYS = 7  # the order is cancelled this long after it was ready for pickup
ENDLESS_SHARE = (0.20, 0.30)  # of a store's unmet demand per product and day
APP_SHARE = 0.55  # of the web / app orders placed in the app


def not_collected(txn_id: str) -> bool:
    return unit_hash("nocollect", txn_id) < NOT_COLLECTED_RATE


def is_boris(txn_id: str) -> bool:
    return unit_hash("boris", txn_id) < BORIS_SHARE


def order_origin(txn_id: str) -> str:
    return "APP" if unit_hash("origin", txn_id) < APP_SHARE else "WEB"


def pick(txn_id: str, options: list[str]) -> str:
    """A stable choice among ``options`` (sorted by the caller)."""
    return options[int(unit_hash("boris-store", txn_id) * len(options))]
