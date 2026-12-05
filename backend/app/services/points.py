"""Reward points: a ledger (reward_ledger), never a balance column. Balance = SUM(delta).

Registered users only (guests have no account to keep points in).
    earned_on_payment   +floor(amount actually paid x earn_per_aed), when the payment is confirmed
    redeemed            -N, written when the payment is confirmed (not at checkout)
    refund_reversal     -earned, on refund
    refund_return       +redeemed, on refund
The UNIQUE (order_id, reason) constraint means each of these happens at most once per order,
even if a webhook or a refund request arrives twice.

Points chosen at checkout are only HELD (orders.points_redeemed on a pending_payment order):
they are deducted when the payment succeeds, and a failed/abandoned payment simply lets them
go. Available = balance - points held by the user's other pending orders, so the same points
cannot be spent on two checkouts at once.
"""
from __future__ import annotations

import math
import uuid
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Order, RewardLedger, User
from app.services import settings_store
from app.services.settings_store import RewardRules

CENT = Decimal("0.01")


def balance(session: Session, user_id: uuid.UUID) -> int:
    return int(session.scalar(select(func.coalesce(func.sum(RewardLedger.delta), 0))
                              .where(RewardLedger.user_id == user_id)))


def held(session: Session, user_id: uuid.UUID, exclude_order: uuid.UUID | None = None) -> int:
    q = select(func.coalesce(func.sum(Order.points_redeemed), 0)).where(
        Order.user_id == user_id, Order.status == "pending_payment")
    if exclude_order is not None:
        q = q.where(Order.id != exclude_order)
    return int(session.scalar(q))


def max_redeemable(price: Decimal, rules: RewardRules) -> int:
    """Most points usable on this price (max_redeem_pct of it), rounded down."""
    cap_aed = price * Decimal(rules.max_redeem_pct) / 100
    return math.floor(cap_aed / rules.point_value_aed)


def available(session: Session, user: User, order: Order) -> int:
    if user.is_guest:
        return 0
    return max(0, balance(session, user.id) - held(session, user.id, exclude_order=order.id))


def amount_due(price: Decimal, points: int, rules: RewardRules) -> Decimal:
    return (price - points * rules.point_value_aed).quantize(CENT, ROUND_HALF_UP)


def earned_for(amount_paid: Decimal, rules: RewardRules) -> int:
    return math.floor(amount_paid * rules.earn_per_aed)


def on_payment(session: Session, order: Order, amount_paid: Decimal) -> int:
    """Deduct the held points and add the earned ones. Returns points earned."""
    user = session.get(User, order.user_id)
    if user is None or user.is_guest:
        return 0
    rules: RewardRules = settings_store.get(session, "reward_rules")
    if order.points_redeemed:
        session.add(RewardLedger(user_id=user.id, order_id=order.id, delta=-order.points_redeemed,
                                 reason="redeemed"))
    earned = earned_for(amount_paid, rules)
    if earned:
        session.add(RewardLedger(user_id=user.id, order_id=order.id, delta=earned,
                                 reason="earned_on_payment"))
    return earned


def on_refund(session: Session, order: Order) -> None:
    """Undo what the payment did. The balance may go below zero if the earned points were
    already spent; then the user cannot redeem until it is positive again (see DECISIONS)."""
    entries = {e.reason: e for e in session.scalars(
        select(RewardLedger).where(RewardLedger.order_id == order.id))}
    if "earned_on_payment" in entries and "refund_reversal" not in entries:
        e = entries["earned_on_payment"]
        session.add(RewardLedger(user_id=e.user_id, order_id=order.id, delta=-e.delta,
                                 reason="refund_reversal"))
    if "redeemed" in entries and "refund_return" not in entries:
        e = entries["redeemed"]
        session.add(RewardLedger(user_id=e.user_id, order_id=order.id, delta=-e.delta,
                                 reason="refund_return"))


def history(session: Session, user_id: uuid.UUID, limit: int = 100) -> list[RewardLedger]:
    return list(session.scalars(select(RewardLedger).where(RewardLedger.user_id == user_id)
                                .order_by(RewardLedger.created_at.desc(), RewardLedger.id.desc())
                                .limit(limit)))
