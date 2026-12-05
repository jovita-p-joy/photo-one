"""Checkout and webhook processing (provider-neutral).

CLAUDE.md rule 3: the order becomes paid ONLY here, from a webhook whose signature checked out.
The webhook is idempotent: webhook_events has UNIQUE (provider, event_key); a second delivery
of the same event finds its row already there and changes nothing.
"""
from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import Order, Payment, User, WebhookEvent
from app.payments import PaymentProvider, WebhookError
from app.payments.base import to_minor
from app.services import order_flow, points, settings_store

CURRENCY = "AED"


class CheckoutError(Exception):
    """Checkout refused. detail is returned to the customer as-is."""
    def __init__(self, status: int, detail: str | dict):
        super().__init__(str(detail))
        self.status, self.detail = status, detail


@dataclass
class CheckoutResult:
    redirect_url: str
    amount_due_aed: Decimal
    points_redeemed: int
    payment_id: uuid.UUID


def checkout(session: Session, order: Order, user: User, provider: PaymentProvider,
             points_to_use: int = 0) -> CheckoutResult:
    """Start a payment for the order. Caller commits on success."""
    # 1. The photo gate: a FAIL verdict cannot be paid for (unless an admin approved it).
    if order.verdict is None:
        raise CheckoutError(409, {"code": "no_photo",
                                  "message": "Upload a photo and wait for the check first."})
    if not order_flow.may_pay(session, order):
        msgs = order_flow.customer_messages(order_flow.latest_report(session, order.id))
        raise CheckoutError(409, {
            "code": "photo_failed",
            "message": "This photo does not meet the requirements, so it can't be paid for. "
                       "Please fix the problems below and upload a new photo.",
            "messages": [m for m in msgs if m.get("level") == "fail"] or msgs,
        })
    if order.status not in order_flow.CHECKOUT_FROM:
        raise CheckoutError(409, {"code": "not_payable",
                                  "message": f"This order can't be paid for now (status: {order.status})."})

    # 2. Points: registered users only, held until the payment succeeds.
    rules = settings_store.get(session, "reward_rules")
    if points_to_use:
        if user.is_guest:
            raise CheckoutError(403, {"code": "points_need_account",
                                      "message": "Create an account to earn and use reward points."})
        # Lock the user row: two checkouts at the same moment must not spend the same points.
        session.get(User, user.id, with_for_update=True)
        allowed = min(points.max_redeemable(order.price_aed, rules), points.available(session, user, order))
        if points_to_use > allowed:
            raise CheckoutError(422, {"code": "too_many_points",
                                      "message": f"You can use at most {allowed} points on this order.",
                                      "max_points": allowed})
    order.points_redeemed = points_to_use
    order.amount_due_aed = points.amount_due(order.price_aed, points_to_use, rules)

    # 3. A new attempt replaces any earlier unfinished one. (If the customer still completes the
    #    old one, its webhook pays the order anyway: see process_webhook.)
    for old in session.scalars(select(Payment).where(Payment.order_id == order.id,
                                                     Payment.status.in_(("created", "pending")))):
        old.status = "cancelled"

    try:
        cs = provider.create_checkout(order, order.amount_due_aed)
    except NotImplementedError as e:
        raise CheckoutError(503, {"code": "provider_unavailable", "message": str(e)})
    payment = Payment(id=uuid.uuid4(), order_id=order.id, provider=provider.name,
                      provider_payment_id=cs.session_id, amount_aed=order.amount_due_aed,
                      points_redeemed=points_to_use, status="pending", is_test=provider.is_test)
    session.add(payment)
    order_flow.set_status(order, "pending_payment")
    return CheckoutResult(cs.redirect_url, order.amount_due_aed, points_to_use, payment.id)


class WebhookRejected(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def process_webhook(session: Session, provider: PaymentProvider, headers: Mapping[str, str],
                    body: bytes) -> dict:
    """Verify, deduplicate and apply one webhook. Commits. Returns {"result": ...} for the
    HTTP response; raises WebhookRejected for 4xx answers."""
    try:
        event = provider.verify_webhook(headers, body)
    except WebhookError as e:
        raise WebhookRejected(400, f"webhook refused: {e}")

    # Idempotency: INSERT ... ON CONFLICT DO NOTHING; no row back = we have seen this event.
    event_row_id = session.scalar(
        insert(WebhookEvent).values(provider=provider.name, event_key=event.event_id,
                                    payload=event.payload)
        .on_conflict_do_nothing(index_elements=["provider", "event_key"])
        .returning(WebhookEvent.id))
    if event_row_id is None:
        session.rollback()
        return {"result": "duplicate"}

    def finish(result: str) -> dict:
        session.get(WebhookEvent, event_row_id).processed = True
        session.commit()
        return {"result": result}

    def reject(status: int, detail: str):
        # Keep the event row (processed = false) so we can see what arrived, then refuse it.
        session.commit()
        raise WebhookRejected(status, detail)

    payment = session.scalar(select(Payment).where(Payment.provider == provider.name,
                                                   Payment.provider_payment_id == event.session_id)
                             .with_for_update())
    if payment is None:
        reject(400, "unknown payment session")
    order = session.get(Order, payment.order_id, with_for_update=True)

    # The money must be exactly what THIS session asked for: same amount, same currency.
    if event.currency.upper() != CURRENCY or event.amount_minor != to_minor(payment.amount_aed):
        reject(400, "amount or currency does not match the payment session")

    if event.type == "payment.completed":
        if payment.status in ("completed", "refunded"):
            return finish("ignored")  # already counted (a second event id for the same payment)
        payment.updated_at = order_flow.now()
        if _payable(session, order):
            _apply_payment(session, order, payment)
            return finish("paid")
        # Money arrived that we cannot apply: the order is already paid (e.g. an older session
        # completed too) or cannot be paid now. Keep the record and flag it for a refund.
        payment.status, payment.needs_refund = "completed", True
        return finish("needs_refund")

    if event.type == "payment.failed":
        # Only the live session can fail the order; a replaced session failing changes nothing.
        if payment.status != "pending" or order.status != "pending_payment":
            return finish("ignored")
        payment.status, payment.updated_at = "failed", order_flow.now()
        order_flow.set_status(order, "payment_failed")
        return finish("payment_failed")
    return finish("ignored")


def _payable(session: Session, order: Order) -> bool:
    """Can a successful payment be applied to this order now? Unpaid, in a checkout status,
    and the photo gate still holds (the customer may have uploaded a new photo since)."""
    return (order.paid_at is None and order.status in order_flow.CHECKOUT_FROM
            and order_flow.may_pay(session, order))


def _apply_payment(session: Session, order: Order, payment: Payment) -> None:
    """Mark the order paid by `payment`, on THAT session's terms (amount, points), and cancel
    the order's other open sessions. Works for any session of the order, old or new."""
    for other in session.scalars(select(Payment).where(Payment.order_id == order.id, Payment.id != payment.id,
                                                       Payment.status.in_(("created", "pending")))):
        other.status = "cancelled"
    payment.status = "completed"
    order.points_redeemed, order.amount_due_aed = payment.points_redeemed, payment.amount_aed
    if order.status != "pending_payment":  # e.g. this session completed after a newer one failed
        order_flow.set_status(order, "pending_payment")
    earned = points.on_payment(session, order, payment.amount_aed)
    order_flow.after_payment(session, order)
    from app.emails import queue_receipt
    queue_receipt(session, order, payment, earned)
