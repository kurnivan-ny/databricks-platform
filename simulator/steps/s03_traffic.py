"""Step 3: store visitors, web sessions, and which members shop today.

Writes ``pos.store_traffic`` and ``pos.web_traffic`` (today's rows grow with the share of
trading hours elapsed). The member visit lists and the number of online orders are handed to
step 4 through ``ctx.data``.
"""

from __future__ import annotations

from datetime import timedelta

from simulator import campaigns, holidays, people, schedule
from simulator import reference as ref
from simulator.config import WEB_SESSIONS_PER_DAY
from simulator.demand import ONLINE_GROWTH
from simulator.model import DayContext

TRAFFIC_NOISE = 0.08
SEASONALITY_NORM = 1.044  # mean of weekday x month factor
CAMPAIGN_BOOST = 1.6
HOME_STORE_SHARE = 0.8
# source, share of sessions, orders per session
WEB_SOURCES = (("DIRECT", 0.35, 0.026), ("SEARCH", 0.40, 0.020), ("SOCIAL", 0.25, 0.012))


def run(ctx: DayContext) -> None:
    _store_traffic(ctx)
    _web_traffic(ctx)
    _members(ctx)


def _store_traffic(ctx: DayContext) -> None:
    for store in ref.STORES:
        mean = schedule.traffic_mean(store, ctx.day)
        if not mean:
            if schedule.store_open(store, ctx.day):  # closed for a holiday: a row with 0 visitors
                ctx.out.upsert("pos.store_traffic", (store.store_id, ctx.day, 0))
            continue
        rng = ctx.rng(3, "traffic", store.store_id)
        visitors = max(0, round(rng.gauss(mean, mean * TRAFFIC_NOISE)))
        ctx.data.traffic[store.store_id] = visitors
        ctx.out.upsert(
            "pos.store_traffic", (store.store_id, ctx.day, round(visitors * ctx.fraction))
        )


def _web_traffic(ctx: DayContext) -> None:
    rng = ctx.rng(3, "web")
    years = (ctx.day - schedule.START_DATE).days / 365.25
    total = (
        WEB_SESSIONS_PER_DAY * (1 + ONLINE_GROWTH) ** years * schedule.online_seasonality(ctx.day)
    )
    total *= rng.gauss(1.0, 0.06)
    promo_effect = 1 + 0.05 * min(3, len(ctx.world.promo_index(ctx.day)))
    orders = 0.0
    for source, share, conversion in WEB_SOURCES:
        sessions = max(0, round(total * share * rng.gauss(1.0, 0.04)))
        views = round(sessions * rng.uniform(4.5, 7.0))
        carts = round(sessions * rng.uniform(0.06, 0.09))
        ctx.data.web[source] = (sessions, views, carts)
        orders += (
            sessions * conversion * promo_effect * holidays.online_conversion(ctx.day)
            * rng.gauss(1.0, 0.05)
        )  # fmt: skip
        f = ctx.fraction
        ctx.out.upsert(
            "pos.web_traffic",
            (ctx.day, source, round(sessions * f), round(views * f), round(carts * f)),
        )
    ctx.data.online_target = max(0, round(orders))


def _members(ctx: DayContext) -> None:
    day = ctx.day
    boosted: set[str] = set()
    for back in range(campaigns.RESPONSE_DAYS + 1):
        campaign = campaigns.campaign_on(day - timedelta(days=back))
        if campaign:
            boosted.update(campaigns.recipients(campaign))
    open_stores = [s for s in ref.STORES if schedule.store_trading(s, day)]
    weights = [s.base_traffic for s in open_stores]
    rng = ctx.rng(3, "members")
    # members shop in store and online: the day's effect is a blend of the two
    effect = 0.7 * holidays.store_factor(day) + 0.3 * holidays.online_factor(day)
    daily = schedule.seasonality(day) * effect / SEASONALITY_NORM / 365.0
    for m in people.members():
        u = rng.random()
        if not m.active(day):
            continue
        p = m.trips_year * daily * (CAMPAIGN_BOOST if m.customer_id in boosted else 1.0)
        if u >= p:
            continue
        if rng.random() < m.online_share:
            ctx.data.online_members.append(m.customer_id)
            continue
        home = ref.STORE_BY_ID[m.home_store_id]
        if not open_stores:  # every store is closed: the visit does not happen
            continue
        if schedule.store_trading(home, day) and rng.random() < HOME_STORE_SHARE:
            store = home
        else:
            store = rng.choices(open_stores, weights=weights)[0]
        ctx.data.member_visits.setdefault(store.store_id, []).append(m.customer_id)
