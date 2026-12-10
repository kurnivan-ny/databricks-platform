"""Marketing campaigns as a pure schedule: one every CAMPAIGN_EVERY_DAYS days.

Recipients depend only on static member attributes, so any later day can recompute them (the
responses are written when the 7-day response window closes) and step 3 can boost the
shopping of members who were targeted.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import lru_cache

from simulator import people
from simulator import reference as ref
from simulator.config import CAMPAIGN_EVERY_DAYS, CAMPAIGN_MAX_RECIPIENTS, START_DATE
from simulator.rng import make_rng

RESPONSE_DAYS = 7
SEGMENTS = ("ALL", "FREQUENT", "ONLINE", "NORTH", "NEW", "SOUTH", "EAST", "WEST")
THEMES = ("Welcome Back", "Member Days", "New Arrivals", "Weekend Sale", "Loyalty Bonus")
UNIT_COST = {"EMAIL": Decimal("0.03"), "SMS": Decimal("0.09")}


@dataclass(frozen=True)
class Campaign:
    campaign_id: str
    name: str
    channel: str
    segment: str
    sent_on: date


def campaign_on(day: date) -> Campaign | None:
    n = (day - START_DATE).days
    if n < 10 or n % CAMPAIGN_EVERY_DAYS != 3:
        return None
    idx = n // CAMPAIGN_EVERY_DAYS
    rng = make_rng("campaign", idx)
    segment = SEGMENTS[idx % len(SEGMENTS)]
    return Campaign(
        f"CMP{day:%Y%m%d}",
        f"{rng.choice(THEMES)} {segment.title()} {day:%b %Y}",
        rng.choice(("EMAIL", "EMAIL", "SMS")),
        segment,
        day,
    )


@lru_cache(maxsize=64)
def recipients(campaign: Campaign) -> tuple[str, ...]:
    day = campaign.sent_on
    eligible = []
    for m in people.members():
        if not m.active(day) or not m.consent_marketing:
            continue
        region = (ref.STORE_BY_ID[m.home_store_id].region or "").upper()
        keep = {
            "ALL": True,
            "FREQUENT": m.trips_year >= 22,
            "ONLINE": m.online_share >= 0.25,
            "NEW": (day - m.joined_at).days <= 90,
        }.get(campaign.segment, region == campaign.segment)
        if keep:
            eligible.append(m.customer_id)
    rng = make_rng("campaign-recipients", campaign.campaign_id)
    if len(eligible) > CAMPAIGN_MAX_RECIPIENTS:
        eligible = sorted(rng.sample(eligible, CAMPAIGN_MAX_RECIPIENTS))
    return tuple(eligible)
