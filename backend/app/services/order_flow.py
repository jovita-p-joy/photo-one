"""The order state machine, in one place. Every status change goes through set_status(), so an
invalid jump (e.g. 'draft' -> 'paid') is refused instead of silently happening.

    draft -upload-> processing -worker-> ready_for_payment    verdict pass/warn, or admin-approved fail
                                      -> reupload_requested   verdict fail / no outputs (retake email)
    ready_for_payment | payment_failed | pending_payment -checkout-> pending_payment
    pending_payment -webhook completed-> paid (+ released)   verdict pass, approved fail, or review off
        "released" = released_at set: at once, or (FINAL_BG_MODEL set) when the render_final
        job has re-made the final files with the best background model (see release())
                                       -> needs_review       verdict warn and review_warn_before_release
    pending_payment -webhook failed-> payment_failed
    needs_review -admin approve-> paid (+ released);   -admin reject-> reupload_requested
    paid | needs_review -admin refund-> refunded

A paid order that was rejected keeps paid_at; its next upload goes straight to paid /
needs_review / reupload_requested (the customer does not pay twice).
Final files are served only when status == 'paid' AND released_at is set (see is_released).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Job, Order, Photo
from app.services import settings_store
from app.services.orders import latest_attempt

# from-status -> statuses it may move to
TRANSITIONS: dict[str, set[str]] = {
    "draft": {"processing"},
    "processing": {"ready_for_payment", "reupload_requested", "draft", "paid", "needs_review"},
    "ready_for_payment": {"processing", "pending_payment", "reupload_requested"},
    "reupload_requested": {"processing", "reupload_requested", "refunded"},
    "pending_payment": {"pending_payment", "paid", "needs_review", "payment_failed"},
    "payment_failed": {"processing", "pending_payment"},
    "needs_review": {"paid", "reupload_requested", "refunded"},
    "paid": {"refunded"},
    "refunded": set(),
    "cancelled": set(),
}

CHECKOUT_FROM = ("ready_for_payment", "payment_failed", "pending_payment")


class InvalidTransition(Exception):
    def __init__(self, old: str, new: str):
        super().__init__(f"order cannot go from {old!r} to {new!r}")
        self.old, self.new = old, new


def set_status(order: Order, new: str) -> None:
    if new not in TRANSITIONS.get(order.status, set()):
        raise InvalidTransition(order.status, new)
    order.status = new


def now() -> datetime:
    return datetime.now(timezone.utc)


def is_released(order: Order) -> bool:
    """May the customer download the final files?"""
    return order.status == "paid" and order.released_at is not None


def latest_original(session: Session, order_id: uuid.UUID) -> Photo | None:
    attempt = latest_attempt(session, order_id)
    if attempt is None:
        return None
    return session.scalar(select(Photo).where(Photo.order_id == order_id, Photo.kind == "original",
                                              Photo.attempt == attempt))


def latest_report(session: Session, order_id: uuid.UUID) -> dict | None:
    """The engine report (jobs.result) of the latest upload, if processing finished."""
    original = latest_original(session, order_id)
    if original is None:
        return None
    return session.scalar(select(Job.result).where(Job.photo_id == original.id, Job.status == "done",
                                                   Job.job_type == "process_photo")
                          .order_by(Job.created_at.desc()).limit(1))


def customer_messages(report: dict | None) -> list[dict]:
    return list((report or {}).get("messages") or [])


def fail_approved(session: Session, order: Order) -> bool:
    """A FAIL verdict an admin overrode (on the latest upload)."""
    original = latest_original(session, order.id)
    return order.verdict == "fail" and original is not None and original.approved_at is not None


def may_pay(session: Session, order: Order) -> bool:
    """CLAUDE.md: checkout only for a pass/warn verdict, or a fail an admin approved."""
    return order.verdict in ("pass", "warn") or fail_approved(session, order)


def needs_review(session: Session, order: Order) -> bool:
    """Should this paid order wait for an admin before its files are released?"""
    if order.verdict != "warn":
        return False  # pass: release; approved fail: an admin already looked at it
    return bool(settings_store.get(session, "review_warn_before_release"))


def release(session: Session, order: Order) -> None:
    """The order may have its final files: status paid, then either hand them out now, or
    (FINAL_BG_MODEL set) queue a render_final job that re-makes them with the best background
    model and hands them out when it finishes (hand_out). Meanwhile the order is "paid" with
    released_at empty: the order page says the final photo is being prepared."""
    from app.config import get_settings
    from app.services import jobs

    set_status(order, "paid")
    original = latest_original(session, order.id)
    if get_settings().final_bg_model and original is not None:
        # force_final: an admin approved a FAIL verdict, so the final files are made anyway.
        jobs.enqueue(session, order.id, original.id, job_type="render_final",
                     payload={"force_final": original.approved_at is not None})
    else:
        hand_out(session, order)


def hand_out(session: Session, order: Order) -> None:
    """Release the final files: downloads allowed from now on, and the "ready" email."""
    from app.emails import queue_download_ready  # late import: emails imports order helpers

    order.released_at = now()
    queue_download_ready(session, order)


def awaiting_final(order: Order) -> bool:
    """Paid, files not handed out yet: a render_final job for it may still apply."""
    return order.status == "paid" and order.released_at is None


def after_payment(session: Session, order: Order) -> None:
    """The payment is confirmed (verified webhook): release now, or wait for review."""
    order.paid_at = order.paid_at or now()
    if needs_review(session, order):
        set_status(order, "needs_review")
    else:
        release(session, order)


def after_processing(session: Session, order: Order, engine_status: str, verdict: str,
                     force_final: bool, report: dict) -> None:
    """The worker finished the LATEST upload of this order (caller checks that)."""
    from app.emails import queue_retake

    order.verdict = verdict
    deliverable = engine_status == "final" or (force_final and engine_status == "preview")
    if not deliverable:
        set_status(order, "reupload_requested")
        queue_retake(session, order, customer_messages(report), note=None)
    elif order.paid_at is not None:
        # Already paid (a rejected photo was replaced): no second payment.
        if needs_review(session, order):
            set_status(order, "needs_review")
        else:
            release(session, order)
    else:
        set_status(order, "ready_for_payment")


def after_job_gave_up(order: Order) -> None:
    """The engine job failed every attempt: let the customer upload again."""
    set_status(order, "reupload_requested" if order.paid_at is not None else "draft")
