"""Step 5: CRM. Members, loyalty ledger, campaigns and their responses, service tickets.

* ``crm.customers``: a member appears on the join date (everyone who joined before the
  history on its first day); the tier is re-rated on the 1st of every month from the points
  earned in the last 12 months; an erasure request blanks the personal data (soft delete).
* ``crm.loyalty_ledger``: 1 point per currency unit of net sales (x tier multiplier) for member
  receipts, a reversal for returns, occasional redemptions, and monthly expiry of half of the
  points earned 12 months ago.
* ``crm.campaigns`` / ``campaign_responses``: sent on the schedule of ``simulator.campaigns``;
  responses are written when the 7-day window has closed.
* ``crm.service_tickets``: opened from returns, delivery problems, complaints and phone calls;
  resolved some hours or days later (a ticket is written open and updated when resolved).
* ``crm.nps_responses`` (phase 12): about 1.5 % of sales receipts answer the 0-10 survey on
  the day of the purchase; the receipt's member id is kept when there is one.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, time, timedelta

from simulator import campaigns, people, sales_ext, schedule, vouchers
from simulator.config import CLOSE_HOUR
from simulator.model import DayContext, Txn

TIER_MULTIPLIER = {"BASIC": 1.0, "SILVER": 1.25, "GOLD": 1.5}
SILVER_POINTS, GOLD_POINTS = 1250, 2900  # earned in the last 12 months
REDEEM_POINTS, REDEEM_CHANCE = 500, 0.03
EXPIRE_SHARE = 0.5
OPEN_RATE = {"EMAIL": 0.32, "SMS": 0.60}
CSAT_WEIGHTS = (0.06, 0.08, 0.16, 0.30, 0.40)
PHONE_TICKETS = (2, 7)  # random count per day, inclusive range


def run(ctx: DayContext) -> None:
    _customers(ctx)
    _loyalty(ctx)
    _campaigns(ctx)
    _tickets(ctx)
    _nps(ctx)
    vouchers.run_day(ctx)
    if ctx.day.weekday() == 0:  # keep the conversion look-back small
        cutoff = ctx.day - timedelta(days=campaigns.RESPONSE_DAYS + 2)
        for cid in list(ctx.world.member_txns):
            kept = [t for t in ctx.world.member_txns[cid] if t[0] >= cutoff]
            if kept:
                ctx.world.member_txns[cid] = kept
            else:
                del ctx.world.member_txns[cid]


# ------------------------------------------------------------------ NPS


def _nps(ctx: DayContext) -> None:
    for txn in ctx.data.txns:
        if txn.txn_type != "SALE" or txn.invalid or not sales_ext.responds(txn.txn_id):
            continue
        online = txn.channel == "ONLINE"
        score = sales_ext.nps_score(txn.txn_id, txn.store_id, online, bool(txn.customer_id))
        ctx.out.insert(
            "crm.nps_responses",
            (
                f"NPS-{txn.txn_id}",
                ctx.day,
                txn.store_id,
                txn.channel,
                txn.txn_id,
                txn.customer_id,
                score,
            ),
        )


# ------------------------------------------------------------------ customers


def _customer_row(m: people.Member, tier: str, day) -> tuple:
    if m.deleted_at is not None and m.deleted_at <= day:
        erased = datetime.combine(m.deleted_at, time(), tzinfo=UTC)
        return (
            m.customer_id,
            "[erased]",
            None,
            None,
            None,
            m.home_store_id,
            m.city,
            tier,
            m.joined_at,
            False,
            True,
            erased,
        )
    return (
        m.customer_id,
        m.full_name,
        m.email,
        m.phone,
        m.birth_date,
        m.home_store_id,
        m.city,
        tier,
        m.joined_at,
        m.consent_marketing,
        False,
        None,
    )


def _customers(ctx: DayContext) -> None:
    world, day = ctx.world, ctx.day
    month_day = day.day == 1
    full_pass = month_day or not world.customers_synced
    if month_day:
        _expire_and_rate(ctx)
    for m in people.members():
        if m.joined_at > day:
            continue
        if not full_pass and m.joined_at != day and m.deleted_at != day:
            continue
        ctx.out.upsert("crm.customers", _customer_row(m, world.crm[m.customer_id].tier, day))
    world.customers_synced = True


def _expire_and_rate(ctx: DayContext) -> None:
    """On the 1st: expire old points, then re-rate every member's tier."""
    world, day = ctx.world, ctx.day
    month = schedule.month_start(day)
    twelve_ago = _months_back(month, 12)
    for m in people.members():
        if not m.active(day):
            continue
        state = world.crm[m.customer_id]
        old = state.earned.get(twelve_ago, 0)
        expire = min(state.balance, int(old * EXPIRE_SHARE)) if old > 0 else 0
        if expire > 0:
            state.balance -= expire
            ctx.out.insert(
                "crm.loyalty_ledger",
                (f"X:{m.customer_id}:{month:%Y%m}", m.customer_id, None, -expire, "EXPIRE", day),
            )
        last12 = sum(state.earned.get(_months_back(month, k), 0) for k in range(1, 13))
        state.tier = (
            "GOLD" if last12 >= GOLD_POINTS else "SILVER" if last12 >= SILVER_POINTS else "BASIC"
        )


def _months_back(month, n: int):
    y, m = divmod(month.year * 12 + month.month - 1 - n, 12)
    return month.replace(year=y, month=m + 1, day=1)


# ------------------------------------------------------------------ loyalty


def _loyalty(ctx: DayContext) -> None:
    world, out = ctx.world, ctx.out
    rng = ctx.rng(5, "loyalty")
    month = schedule.month_start(ctx.day)
    for txn in ctx.data.txns:
        if txn.invalid or not txn.customer_id:
            continue
        state = world.crm[txn.customer_id]
        mult = TIER_MULTIPLIER[state.tier]
        if txn.txn_type == "SALE":
            points = math.floor(float(txn.net) * mult)
            if points > 0:
                state.balance += points
                state.earned[month] += points
                out.insert(
                    "crm.loyalty_ledger",
                    (f"E:{txn.txn_id}", txn.customer_id, txn.txn_id, points, "EARN", ctx.day),
                )
            if state.balance >= REDEEM_POINTS and rng.random() < REDEEM_CHANCE:
                state.balance -= REDEEM_POINTS
                out.insert(
                    "crm.loyalty_ledger",
                    (
                        f"R:{txn.txn_id}",
                        txn.customer_id,
                        txn.txn_id,
                        -REDEEM_POINTS,
                        "REDEEM",
                        ctx.day,
                    ),
                )
        else:
            points = math.floor(-float(txn.net) * mult)
            if points > 0:
                state.balance -= points
                state.earned[month] -= points
                out.insert(
                    "crm.loyalty_ledger",
                    (f"V:{txn.txn_id}", txn.customer_id, txn.txn_id, -points, "REVERSAL", ctx.day),
                )


# ------------------------------------------------------------------ campaigns


def _campaigns(ctx: DayContext) -> None:
    day, world = ctx.day, ctx.world
    sent = campaigns.campaign_on(day)
    if sent:
        sent_at = datetime.combine(day, time(10))
        if ctx.visible(sent_at):
            cost = len(campaigns.recipients(sent)) * campaigns.UNIT_COST[sent.channel]
            ctx.out.upsert(
                "crm.campaigns",
                (
                    sent.campaign_id,
                    sent.name,
                    sent.channel,
                    sent.segment,
                    sent_at,
                    schedule.money(cost),
                ),
            )
    closing = campaigns.campaign_on(day - timedelta(days=campaigns.RESPONSE_DAYS))
    if not closing or not ctx.complete:
        return
    window_end = closing.sent_on + timedelta(days=campaigns.RESPONSE_DAYS)
    for cid in campaigns.recipients(closing):
        rng = ctx.rng(5, "response", closing.campaign_id, cid)
        opened = rng.random() < OPEN_RATE[closing.channel]
        converted = None
        if opened or rng.random() < 0.2:
            for when, txn_id in world.member_txns.get(cid, ()):
                if closing.sent_on <= when <= window_end:
                    converted = txn_id
                    break
        ctx.out.insert("crm.campaign_responses", (closing.campaign_id, cid, opened, converted))


# ------------------------------------------------------------------ service tickets


def _tickets(ctx: DayContext) -> None:
    world = ctx.world
    cutoff = ctx.now if not ctx.complete else datetime.combine(ctx.day, time(CLOSE_HOUR, 59))
    for ticket_id in sorted(world.open_tickets):
        _settle(ctx, world.open_tickets[ticket_id], cutoff)

    rng = ctx.rng(5, "tickets")
    n = 0
    candidates: list[tuple[Txn, str]] = []
    for txn in ctx.data.txns:
        if txn.invalid:
            continue
        if txn.txn_type == "RETURN" and txn.customer_id and rng.random() < 0.25:
            candidates.append((txn, "RETURN"))
        elif txn.channel == "ONLINE" and txn.txn_type == "SALE" and rng.random() < 0.04:
            candidates.append((txn, "DELIVERY"))
        elif txn.customer_id and txn.txn_type == "SALE" and rng.random() < 0.008:
            candidates.append((txn, "COMPLAINT"))
    for txn, reason in candidates:
        n += 1
        opened = min(
            datetime.combine(ctx.day, time(CLOSE_HOUR)),
            txn.ts + timedelta(minutes=rng.randrange(5, 180)),
        )
        _open(ctx, n, txn.customer_id, txn.store_id or "S900", txn.channel, reason, opened, cutoff)
    members = people.members()
    for _ in range(rng.randrange(PHONE_TICKETS[0], PHONE_TICKETS[1] + 1)):
        n += 1
        member = members[rng.randrange(len(members))]
        opened = datetime.combine(ctx.day, time(8)) + timedelta(seconds=rng.randrange(12 * 3600))
        reason = rng.choices(("COMPLAINT", "DELIVERY", "RETURN"), weights=(0.5, 0.35, 0.15))[0]
        if member.active(ctx.day):  # only existing members call
            _open(ctx, n, member.customer_id, member.home_store_id, "PHONE", reason, opened, cutoff)


def _open(ctx, n, customer, store, channel, reason, opened, cutoff) -> None:
    if not ctx.visible(opened):
        return
    ticket_id = f"T{ctx.day:%Y%m%d}-{n:03d}"
    _settle(ctx, (ticket_id, customer, store, channel, reason, opened), cutoff)


def _settle(ctx: DayContext, ticket: tuple, cutoff: datetime) -> None:
    """Write a ticket, resolved if its (deterministic) resolution time has passed."""
    ticket_id, customer, store, channel, reason, opened = ticket
    rng = ctx.rng(5, "resolve", ticket_id)
    hours = min(240.0, max(0.25, rng.lognormvariate(math.log(20), 0.9)))
    resolved = opened + timedelta(hours=hours)
    csat = rng.choices((1, 2, 3, 4, 5), weights=CSAT_WEIGHTS)[0]
    if resolved <= cutoff:
        ctx.world.open_tickets.pop(ticket_id, None)
        row = (
            ticket_id,
            customer,
            store,
            channel,
            reason,
            opened,
            resolved.replace(microsecond=0),
            csat,
        )
    else:
        ctx.world.open_tickets[ticket_id] = ticket
        row = (ticket_id, customer, store, channel, reason, opened, None, None)
    ctx.out.upsert("crm.service_tickets", row)
