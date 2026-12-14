"""Truck trips: the delivery orders that leave a DC on one day with one transporter share trucks.

A delivery order (``scm.delivery_orders``) is one store's load. When its goods issue is done the
orders of the same DC, day and transporter are put on trips in route order (nearest store
first): at most 4 stops and one truck of cargo per trip, then the smallest vehicle that holds
the load is chosen. ``loaded_units`` is exactly the sum of the shipped quantities of the stops,
so the trip tables always agree with ``scm.do_lines``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from itertools import pairwise

from simulator import reference as ref
from simulator.rng import make_rng

# vehicle type, capacity in units, capacity in m3 (smallest first)
VEHICLES = (("VAN", 450, 6.5), ("TRUCK_4T", 1100, 15.0), ("TRUCK_8T", 2400, 32.0))
MAX_STOPS = 4
# m3 per unit by category (packed)
VOLUME_PER_UNIT = {"Apparel": 0.012, "Footwear": 0.022, "Accessories": 0.008, "Beauty": 0.006,
                   "Home": 0.018, "Food & Grocery": 0.004}  # fmt: skip
# km from a DC to the cities it serves, and between two stores of the same city
DISTANCE_KM = {
    ("Northport", "Northport"): 14,
    ("Northport", "Eastfield"): 135,
    ("Southbay", "Southbay"): 16,
    ("Southbay", "Westlake"): 160,
}
SAME_CITY_KM = 8


@dataclass(frozen=True)
class Stop:
    do_id: str
    store_id: str
    units: int
    m3: float


def order_stop(order) -> Stop | None:
    """The load of a delivery order after goods issue (None if nothing was shipped)."""
    units, m3 = 0, 0.0
    for line in order.lines:
        shipped = line.shipped or 0
        units += shipped
        m3 += shipped * VOLUME_PER_UNIT[ref.PRODUCT_BY_ID[line.product_id].category]
    return Stop(order.do_id, order.store_id, units, m3) if units else None


def route_km(dc_id: str, stops: list[Stop]) -> float:
    """Round trip: DC to the first store, between stores, and back from the last one."""
    dc_city = ref.DC_BY_ID[dc_id].city
    cities = [ref.STORE_BY_ID[s.store_id].city for s in stops]
    out = DISTANCE_KM[(dc_city, cities[0])]
    for a, b in pairwise(cities):
        out += (
            SAME_CITY_KM if a == b else abs(DISTANCE_KM[(dc_city, b)] - DISTANCE_KM[(dc_city, a)])
        )
    return out + DISTANCE_KM[(dc_city, cities[-1])]


def vehicle_for(units: int, m3: float) -> tuple[str, int, float]:
    for vehicle in VEHICLES:
        if units <= vehicle[1] and m3 <= vehicle[2]:
            return vehicle
    raise ValueError(f"load of {units} units / {m3:.1f} m3 does not fit any vehicle")


def build_trips(day: date, orders: list) -> tuple[list[tuple], list[tuple]]:
    """(``scm.truck_trips`` rows, ``scm.truck_trip_stops`` rows) of the orders issued on ``day``."""
    groups: dict[tuple[str, str], list[Stop]] = {}
    for order in sorted(orders, key=lambda o: o.do_id):
        stop = order_stop(order)
        if stop:
            groups.setdefault((order.dc_id, order.transporter_id), []).append(stop)
    trips, stop_rows = [], []
    biggest = VEHICLES[-1]
    for (dc_id, transporter), stops in sorted(groups.items()):
        dc_city = ref.DC_BY_ID[dc_id].city
        stops.sort(
            key=lambda s: (DISTANCE_KM[(dc_city, ref.STORE_BY_ID[s.store_id].city)], s.store_id)
        )
        batches: list[list[Stop]] = [[]]
        for stop in stops:
            current = batches[-1]
            if current and (
                len(current) >= MAX_STOPS
                or sum(s.units for s in current) + stop.units > biggest[1]
                or sum(s.m3 for s in current) + stop.m3 > biggest[2]
            ):
                batches.append([])
            batches[-1].append(stop)
        for n, batch in enumerate(batches, start=1):
            trip_id = f"TRP-{day:%y%m%d}-{dc_id}-{transporter}-{n}"
            units, m3 = sum(s.units for s in batch), sum(s.m3 for s in batch)
            vehicle, cap_units, cap_m3 = vehicle_for(units, m3)
            km = route_km(dc_id, batch) * make_rng("trip-km", trip_id).uniform(0.97, 1.06)
            trips.append(
                (trip_id, dc_id, day, transporter, vehicle, cap_units, cap_m3, units,
                 round(m3, 2), len(batch), round(km, 1), round(units / cap_units, 4))
            )  # fmt: skip
            stop_rows += [
                (trip_id, i, s.do_id, s.store_id, s.units) for i, s in enumerate(batch, start=1)
            ]
    return trips, stop_rows
