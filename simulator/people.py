"""Members (crm.customers) and staff (hr.employees) as deterministic plans.

Both are generated once from the seed up to the planning horizon; the daily steps only look
up who exists on a given day. Names, e-mails and phone numbers are made up (the .example
domain and the 555 number range are reserved for fiction).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache

from simulator import reference as ref
from simulator.config import (
    HORIZON_END,
    MEMBERS,
    MEMBERS_AT_START,
    START_DATE,
    TRIPS_PER_MEMBER_YEAR,
)
from simulator.rng import make_rng

FIRST_NAMES = [
    "Alex",
    "Bella",
    "Carlos",
    "Dewi",
    "Elena",
    "Farid",
    "Grace",
    "Hana",
    "Ivan",
    "Julia",
    "Kenji",
    "Lena",
    "Mateo",
    "Nadia",
    "Omar",
    "Priya",
    "Quinn",
    "Rosa",
    "Samir",
    "Tara",
    "Umar",
    "Vera",
    "Wen",
    "Xena",
    "Yusuf",
    "Zara",
    "Adam",
    "Bruno",
    "Chloe",
    "Diego",
    "Emma",
    "Felix",
    "Gita",
    "Hugo",
    "Iris",
    "Jonas",
    "Kira",
    "Liam",
    "Maya",
    "Noah",
]
LAST_NAMES = [
    "Anders",
    "Brown",
    "Chen",
    "Diaz",
    "Evans",
    "Fischer",
    "Garcia",
    "Hughes",
    "Ibrahim",
    "Jones",
    "Khan",
    "Lopez",
    "Meyer",
    "Nguyen",
    "Olsen",
    "Patel",
    "Quist",
    "Rossi",
    "Silva",
    "Tanaka",
    "Usman",
    "Vargas",
    "Wang",
    "Xu",
    "Young",
    "Zhang",
    "Abbott",
    "Baker",
    "Cohen",
    "Dubois",
    "Eriksen",
    "Ferrari",
    "Gupta",
    "Haddad",
    "Ito",
    "Jensen",
    "Kovacs",
    "Larsen",
]


@dataclass(frozen=True)
class Member:
    customer_id: str
    full_name: str
    email: str
    phone: str
    birth_date: date
    home_store_id: str
    city: str
    joined_at: date
    consent_marketing: bool
    trips_year: float  # purchase trips per year (stores and online)
    online_share: float  # share of those trips made online
    deleted_at: date | None  # right-to-erasure request: stops shopping, soft-deleted

    def active(self, day: date) -> bool:
        return self.joined_at <= day and (self.deleted_at is None or day < self.deleted_at)


@lru_cache(maxsize=1)
def members() -> tuple[Member, ...]:
    rng = make_rng("members")
    stores = [s for s in ref.STORES]
    result = []
    for i in range(1, MEMBERS + 1):
        if i <= MEMBERS_AT_START:
            joined = START_DATE - timedelta(days=rng.randrange(1, 900))
        else:
            joined = START_DATE + timedelta(days=rng.randrange((HORIZON_END - START_DATE).days))
        # home store: a store open at the join date, busier stores more likely
        open_stores = [s for s in stores if s.open_date <= max(joined, START_DATE)]
        home = rng.choices(open_stores, weights=[s.base_traffic for s in open_stores])[0]
        first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        deleted = None
        if rng.random() < 0.012:
            deleted = max(joined, START_DATE) + timedelta(days=rng.randrange(60, 600))
        result.append(
            Member(
                f"C{i:05d}",
                f"{first} {last}",
                f"{first}.{last}{i}@example.com".lower(),
                f"+1-555-{rng.randrange(100, 999)}-{rng.randrange(1000, 9999)}",
                date(1950, 1, 1) + timedelta(days=rng.randrange(55 * 365)),
                home.store_id,
                home.city,
                joined,
                rng.random() < 0.7,
                min(60.0, max(2.0, rng.gammavariate(2.0, TRIPS_PER_MEMBER_YEAR / 2))),
                rng.betavariate(1.2, 6.0),
                deleted,
            )
        )
    return tuple(result)


@lru_cache(maxsize=1)
def member_by_id() -> dict[str, Member]:
    return {m.customer_id: m for m in members()}


# ----------------------------------------------------------------------------- staff


@dataclass(frozen=True)
class Employee:
    employee_id: str
    full_name: str
    email: str
    phone: str
    location_id: str
    role: str
    contract: str  # FULL | PART
    hourly_rate: Decimal
    hired_at: date
    left_at: date | None  # last day of employment
    days_off: tuple[int, ...]  # weekdays (0 = Monday) the employee does not work
    block: int  # 0 early, 1 late shift block

    def employed(self, day: date) -> bool:
        return self.hired_at <= day and (self.left_at is None or day <= self.left_at)


STORE_ROLES = (
    ("Store Manager", 1, 21.0),
    ("Supervisor", 1, 16.5),
    ("Cashier", 0.35, 12.0),
    ("Sales Associate", 0.65, 12.5),
)
DC_ROLES = (
    ("DC Supervisor", 0.08, 18.0),
    ("Picker", 0.4, 13.0),
    ("Packer", 0.25, 12.5),
    ("Forklift Driver", 0.12, 14.5),
    ("Receiver", 0.15, 13.0),
)
DC_HEADCOUNT = {"DC01": 8, "DC02": 7}
STAFF_PER_M2 = 70


def headcount(location_id: str) -> int:
    if location_id in DC_HEADCOUNT:
        return DC_HEADCOUNT[location_id]
    return max(5, round(ref.STORE_BY_ID[location_id].selling_area_m2 / STAFF_PER_M2))


def _role_plan(location_id: str, n: int) -> list[tuple[str, float]]:
    roles = DC_ROLES if location_id in DC_HEADCOUNT else STORE_ROLES
    plan: list[tuple[str, float]] = []
    for role, share, rate in roles:
        count = int(share) if share >= 1 else round(share * n)
        plan += [(role, rate)] * count
    while len(plan) < n:
        plan.append(plan[-1])
    return plan[:n]


@lru_cache(maxsize=1)
def employees() -> tuple[Employee, ...]:
    """All employees ever, ids in hiring order. A slot is refilled the day after its holder
    leaves (turnover about 25 % a year); a new store hires 21 days before opening."""
    rng = make_rng("employees")
    pending = []  # (hired_at, location, role, rate, left_at)
    locations = [s.store_id for s in ref.STORES] + [d.dc_id for d in ref.DCS]
    for loc in locations:
        opened = ref.STORE_BY_ID[loc].open_date if loc in ref.STORE_BY_ID else START_DATE
        for role, rate in _role_plan(loc, headcount(loc)):
            hired = (
                START_DATE - timedelta(days=rng.randrange(20, 1500))
                if opened <= START_DATE
                else opened - timedelta(days=21)
            )
            slot_rate = rate
            while hired <= HORIZON_END:
                tenure = int(rng.expovariate(1 / 1100)) + 120
                left = hired + timedelta(days=tenure)
                last = None if left > HORIZON_END else left
                rate_paid = round(slot_rate * rng.uniform(0.92, 1.1), 2)
                if last is None or last >= START_DATE:  # left before the history: not in scope
                    pending.append((hired, loc, role, rate_paid, last))
                if last is None:
                    break
                hired = last + timedelta(days=1)
                slot_rate = rate * 0.95  # a replacement starts a little lower
    pending.sort(key=lambda p: (p[0], p[1], p[2]))
    result = []
    for i, (hired, loc, role, rate, last) in enumerate(pending, start=1):
        first, surname = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        contract = (
            "FULL" if role.endswith(("Manager", "Supervisor")) or rng.random() < 0.6 else "PART"
        )
        n_off = 2 if contract == "FULL" else 4
        result.append(
            Employee(
                f"E{i:04d}",
                f"{first} {surname}",
                f"{first}.{surname}.e{i}@example.com".lower(),
                f"+1-555-{rng.randrange(100, 999)}-{rng.randrange(1000, 9999)}",
                loc,
                role,
                contract,
                Decimal(str(rate)).quantize(Decimal("0.01")),
                hired,
                last,
                tuple(sorted(rng.sample(range(7), n_off))),
                rng.randrange(2),
            )
        )
    return tuple(result)
