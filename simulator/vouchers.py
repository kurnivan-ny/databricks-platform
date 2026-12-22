"""O2O vouchers (``crm.vouchers``, ``crm.voucher_redemptions``).

* **Issue**: a member gets a voucher in one channel. Store campaigns print it on a member's store
  receipt (about 10 % of them); online campaigns send it after a member's online order (about
  15 %) and, every Monday, to a few active members as an app message. A member gets at most one
  voucher a day. A voucher is valid from the day after it is issued up to its expiry date.
* **Redeem**: a member's later SALE receipt, in either channel, uses one active voucher when the
  receipt reaches the minimum spend. A voucher used in the channel it was issued in is a
  same-channel redemption, the other one cross-channel (online to store, store to online): members
  mostly shop in store, so most online vouchers are redeemed in store. About a fifth of the
  vouchers are never used.
* **The receipt carries the discount**: the amount is added to ``discount_amount`` of its lines
  (``promo_id`` stays NULL: the retailer funds a voucher, there is no supplier claim; consignment
  lines are left out so their commission cost stays right). Net sales of the receipt, loyalty
  points, returns and every sales check therefore see the voucher without a special case.
* **Expire**: the day after the expiry date an unused voucher becomes EXPIRED.

Forward-only: nothing reads or writes before the first run of this code. State is the ACTIVE
vouchers in the World, loaded from the database as of the first day of the run; every decision is
a pure function of ids and days, so a re-run writes the same rows.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal

from simulator import people, terms
from simulator.config import ONLINE_STORE_ID
from simulator.model import DayContext, Txn
from simulator.sales_ext import unit_hash

# campaign_id: (channel, type, value, cap, min spend, days valid)
CAMPAIGNS: dict[str, tuple[str, str, int, int | None, int, int]] = {
    "ONL-APP-10": ("ONLINE", "PERCENT", 10, 10, 30, 14),
    "ONL-CART-5": ("ONLINE", "FIXED", 5, None, 35, 14),
    "STO-RECEIPT-3": ("STORE", "FIXED", 3, None, 20, 21),
    "STO-LOYAL-5PCT": ("STORE", "PERCENT", 5, 6, 25, 30),
}
STORE_ISSUE_RATE = 0.10  # of a member's store receipts
ONLINE_ISSUE_RATE = 0.15  # of a member's online orders
MONDAY_PUSH = 25  # members who get an app voucher on Mondays
UNUSED_SHARE = 0.20  # of the vouchers are never redeemed
SAME_CHANNEL_USE = 0.40  # chance a holder uses the voucher on a receipt in its own channel
CROSS_CHANNEL_USE = 0.30  # ... on a receipt in the other channel
CENT = Decimal("0.01")


@dataclass
class Voucher:
    voucher_id: str
    customer_id: str
    campaign_id: str
    channel: str  # STORE | ONLINE
    store_id: str
    voucher_type: str  # FIXED | PERCENT
    value: Decimal
    max_discount: Decimal | None
    min_spend: Decimal
    issue_date: date
    issued_at: datetime
    expiry_date: date
    status: str = "ACTIVE"

    @property
    def unused(self) -> bool:
        return unit_hash("vc-unused", self.voucher_id) < UNUSED_SHARE

    def row(self, status: str | None = None) -> tuple:
        return (
            self.voucher_id, self.customer_id, self.campaign_id, self.channel, self.store_id,
            self.voucher_type, self.value, self.max_discount, self.min_spend, self.issue_date,
            self.issued_at.replace(microsecond=0), self.expiry_date, status or self.status,
        )  # fmt: skip


def new_voucher(
    campaign_id: str, voucher_id: str, customer_id: str, store_id: str, ts: datetime
) -> Voucher:
    channel, kind, value, cap, min_spend, days = CAMPAIGNS[campaign_id]
    return Voucher(
        voucher_id, customer_id, campaign_id, channel, store_id, kind, Decimal(value),
        Decimal(cap) if cap else None, Decimal(min_spend), ts.date(),
        ts.replace(microsecond=0), ts.date() + timedelta(days=days),
    )  # fmt: skip


def hold(world, voucher: Voucher) -> None:
    world.vouchers.setdefault(voucher.customer_id, {})[voucher.voucher_id] = voucher


def release(world, voucher: Voucher) -> None:
    held = world.vouchers.get(voucher.customer_id, {})
    held.pop(voucher.voucher_id, None)
    if not held:
        world.vouchers.pop(voucher.customer_id, None)


# ------------------------------------------------------------------ redeem (step 4)


def _eligible(txn: Txn) -> list:
    """Lines a voucher may lower: no promotion (supplier funded) and not consignment."""
    return [
        line
        for line in txn.lines
        if line.promo_id is None and terms.commission_pct(line.product_id, txn.day) is None
    ]


def amount_for(voucher: Voucher, eligible_net: Decimal) -> Decimal:
    if voucher.voucher_type == "FIXED":
        amount = voucher.value
    else:
        amount = (eligible_net * voucher.value / 100).quantize(CENT, ROUND_HALF_UP)
        if voucher.max_discount is not None:
            amount = min(amount, voucher.max_discount)
    return min(amount, eligible_net)


def redeem(ctx: DayContext, txn: Txn) -> None:
    """Use one active voucher of the receipt's member on this receipt (called right after the
    basket is filled, before returns copy the lines)."""
    if txn.txn_type != "SALE" or not txn.customer_id or not txn.lines or txn.invalid:
        return
    held = ctx.world.vouchers.get(txn.customer_id)
    if not held:
        return
    total = txn.net
    for voucher in sorted(held.values(), key=lambda v: v.voucher_id):
        if (
            voucher.issue_date >= ctx.day
            or voucher.expiry_date < ctx.day
            or total < voucher.min_spend
            or voucher.unused
        ):
            continue
        chance = SAME_CHANNEL_USE if voucher.channel == txn.channel else CROSS_CHANNEL_USE
        if unit_hash("vc-use", voucher.voucher_id, ctx.day, txn.txn_id) >= chance:
            continue
        lines = sorted(_eligible(txn), key=lambda x: (-x.net, x.line_no))
        amount = amount_for(voucher, sum((x.net for x in lines), Decimal(0)))
        if amount <= 0:
            continue
        left = amount
        for line in lines:  # largest lines first, never below zero
            part = min(left, line.net)
            line.discount_amount += part
            left -= part
        voucher.status = "REDEEMED"
        release(ctx.world, voucher)
        ctx.data.voucher_redemptions.append((voucher, txn, amount))
        return


# ------------------------------------------------------------------ issue and write (step 5)


def run_day(ctx: DayContext) -> None:
    world, day = ctx.world, ctx.day
    changed: dict[str, Voucher] = {}  # vouchers whose row is written today

    for held in list(world.vouchers.values()):  # expired the day after the expiry date
        for voucher in list(held.values()):
            if voucher.expiry_date < day:
                voucher.status = "EXPIRED"
                release(world, voucher)
                changed[voucher.voucher_id] = voucher

    redeemed_at = {v.voucher_id: txn.ts for v, txn, _ in ctx.data.voucher_redemptions}
    for voucher, _txn, _ in ctx.data.voucher_redemptions:
        changed[voucher.voucher_id] = voucher

    seq, given = 0, set()
    receipts = sorted(
        (t for t in ctx.data.day_txns if t.txn_type == "SALE" and t.customer_id and not t.invalid),
        key=lambda t: t.txn_id,
    )
    for txn in receipts:
        online = txn.channel == "ONLINE"
        rate = ONLINE_ISSUE_RATE if online else STORE_ISSUE_RATE
        if txn.customer_id in given or unit_hash("vc-issue", txn.txn_id) >= rate:
            continue
        pool = [c for c, spec in CAMPAIGNS.items() if (spec[0] == "ONLINE") == online]
        campaign = pool[int(unit_hash("vc-campaign", txn.txn_id) * len(pool))]
        seq += 1
        given.add(txn.customer_id)
        voucher = new_voucher(
            campaign, f"V{day:%Y%m%d}-{seq:04d}", txn.customer_id,
            ONLINE_STORE_ID if online else txn.store_id, txn.ts,
        )  # fmt: skip
        hold(world, voucher)
        changed[voucher.voucher_id] = voucher

    if day.weekday() == 0:  # Monday app push to a few active members
        rng = ctx.rng(5, "voucher-push")
        active = [m.customer_id for m in people.members() if m.active(day) and m.consent_marketing]
        for customer in sorted(rng.sample(active, min(MONDAY_PUSH, len(active)))):
            if customer in given:
                continue
            seq += 1
            given.add(customer)
            ts = datetime.combine(day, time(10)) + timedelta(minutes=rng.randrange(60))
            voucher = new_voucher(
                "ONL-APP-10", f"V{day:%Y%m%d}-{seq:04d}", customer, ONLINE_STORE_ID, ts
            )
            hold(world, voucher)
            changed[voucher.voucher_id] = voucher

    for voucher in sorted(changed.values(), key=lambda v: v.voucher_id):
        issued_today = voucher.issue_date == day
        if issued_today and not ctx.visible(voucher.issued_at):
            continue  # the voucher does not exist yet at the time of the run
        done = voucher.status == "EXPIRED" or (
            voucher.status == "REDEEMED" and ctx.visible(redeemed_at[voucher.voucher_id])
        )
        ctx.out.upsert("crm.vouchers", voucher.row(voucher.status if done else "ACTIVE"))
    for voucher, txn, amount in ctx.data.voucher_redemptions:
        if ctx.visible(txn.ts):
            ctx.out.insert(
                "crm.voucher_redemptions",
                (voucher.voucher_id, txn.txn_id, day, txn.ts, txn.channel, txn.store_id, amount),
            )
