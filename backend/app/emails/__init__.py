"""Transactional emails: templates, queueing and sending.

queue_*() add an email_log row (status 'queued') and a 'send_email' job IN THE CALLER'S
TRANSACTION, so an email exists exactly when the change it announces is committed (no "paid"
email for a payment that rolled back). The worker then calls send_queued(): render, send,
mark the log 'sent' or record the error; the jobs queue retries with backoff and the log ends
'failed' after the last attempt.

Templates live in app/emails/templates as <name>.html (a body fragment, wrapped in
_layout.html) and <name>.txt, filled with string.Template ($name). Every value is
HTML-escaped; lists (check messages) are turned into <li> items here, from escaped parts.
"""
from __future__ import annotations

import html
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from string import Template

from sqlalchemy.orm import Session

from app import signing
from app.config import get_settings
from app.emails.providers import (DevProvider, EmailProvider, EmailSendError, get_email_provider,
                                  set_email_provider)
from app.models import DocumentRule, EmailLog, Order, Payment, User
from app.services import jobs, settings_store

TEMPLATES_DIR = Path(__file__).parent / "templates"

SUBJECTS = {
    "order_received": "We received your order #$order_ref",
    "retake_needed": "Please retake your photo (order #$order_ref)",
    "download_ready": "Your photo is ready to download (order #$order_ref)",
    "payment_receipt": "Payment receipt for order #$order_ref",
    "verify_email": "Please confirm your email address",
}


# ------------------------------------------------------------------ rendering

def _fragments(template: str, ctx: dict) -> dict:
    """Derived values built from lists / optional parts (html already escaped)."""
    e = html.escape
    extra: dict[str, str] = {}
    if template == "retake_needed":
        msgs = ctx.get("messages") or ["The photo does not meet the requirements."]
        extra["messages_html"] = "\n".join(f"<li>{e(m)}</li>" for m in msgs)
        extra["messages_text"] = "\n".join(f"- {m}" for m in msgs)
        note = ctx.get("note")
        extra["note_html"] = (f'<p style="background:#fff8e1;padding:10px 12px;border-radius:6px;">'
                              f"<strong>Note from our team:</strong> {e(note)}</p>") if note else ""
        extra["note_text"] = f"\nNote from our team: {note}\n" if note else ""
    if template == "payment_receipt":
        earned = int(ctx.get("points_earned") or 0)
        extra["points_html"] = f"<p>You earned <strong>{earned}</strong> reward points with this order.</p>" if earned else ""
        extra["points_text"] = f"You earned {earned} reward points with this order." if earned else ""
        if ctx.get("in_review"):
            msg = ("A member of our team is checking your photo. We will email you the download "
                   "link shortly (usually within one working day).")
        else:
            msg = "Your download link is in a separate email."
        extra["release_html"], extra["release_text"] = f"<p>{e(msg)}</p>", msg
    return extra


def render(template: str, ctx: dict) -> tuple[str, str, str]:
    """(subject, html, text). Raises KeyError if the template needs a value ctx lacks."""
    plain = {k: str(v) for k, v in ctx.items() if not isinstance(v, (list, dict)) and v is not None}
    frags = _fragments(template, ctx)
    subject = Template(SUBJECTS[template]).substitute(plain)
    safe = {k: html.escape(v) for k, v in plain.items()} | frags
    body = Template((TEMPLATES_DIR / f"{template}.html").read_text(encoding="utf-8")).substitute(safe)
    page = Template((TEMPLATES_DIR / "_layout.html").read_text(encoding="utf-8")).substitute(
        subject=html.escape(subject), body_html=body)
    text = Template((TEMPLATES_DIR / f"{template}.txt").read_text(encoding="utf-8")).substitute(plain | frags)
    return subject, page, text


# ------------------------------------------------------------------ queueing

def queue_email(session: Session, template: str, to: str, context: dict,
                order_id: uuid.UUID | None = None, user_id: uuid.UUID | None = None) -> EmailLog:
    """Log + job, in the caller's transaction (caller commits)."""
    render(template, context)  # fail NOW (in the request) if the context is incomplete
    log = EmailLog(order_id=order_id, user_id=user_id, to_email=to, template=template,
                   subject=Template(SUBJECTS[template]).safe_substitute(
                       {k: str(v) for k, v in context.items()}), status="queued")
    session.add(log)
    session.flush()  # log.id for the job payload
    jobs.enqueue(session, order_id, None, job_type="send_email",
                 payload={"email_log_id": log.id, "context": context})
    return log


def frontend_url(path: str) -> str:
    return get_settings().frontend_origin.rstrip("/") + path


def order_ref(order: Order) -> str:
    return str(order.id)[:8].upper()


def _order_ctx(session: Session, order: Order) -> tuple[User, dict]:
    user = session.get(User, order.user_id)
    doc = session.get(DocumentRule, order.document_rule_id)
    return user, {"order_ref": order_ref(order), "document_name": doc.name,
                  "order_url": frontend_url(f"/orders/{order.id}")}


def _money(x: Decimal) -> str:
    return f"{x:.2f}"


def queue_order_received(session: Session, order: Order) -> None:
    user, ctx = _order_ctx(session, order)
    queue_email(session, "order_received", user.email, ctx | {"price": _money(order.price_aed)},
                order.id, user.id)


def queue_retake(session: Session, order: Order, messages: list[dict], note: str | None) -> None:
    user, ctx = _order_ctx(session, order)
    # Only what the customer must fix (fail first); warnings too if there is no fail.
    fails = [m["message_for_user"] for m in messages if m.get("level") == "fail"]
    texts = fails or [m["message_for_user"] for m in messages if m.get("message_for_user")]
    queue_email(session, "retake_needed", user.email, ctx | {"messages": texts, "note": note},
                order.id, user.id)


def download_link(order: Order, days: int) -> str:
    """A long-lived link to the order's download PAGE (which hands out 5-minute file URLs)."""
    exp, sig = signing.sign(f"download:{order.id}", days * 86400)
    return f"{get_settings().public_api_url}/api/orders/{order.id}/download?exp={exp}&sig={sig}"


def queue_download_ready(session: Session, order: Order) -> None:
    user, ctx = _order_ctx(session, order)
    days = int(settings_store.get(session, "download_link_days"))
    queue_email(session, "download_ready", user.email,
                ctx | {"download_url": download_link(order, days), "days": days}, order.id, user.id)


def queue_receipt(session: Session, order: Order, payment: Payment, points_earned: int) -> None:
    user, ctx = _order_ctx(session, order)
    rules = settings_store.get(session, "reward_rules")
    paid_at = (order.paid_at or datetime.now(timezone.utc)).strftime("%d %b %Y %H:%M UTC")
    queue_email(session, "payment_receipt", user.email, ctx | {
        "price": _money(order.price_aed), "amount_paid": _money(payment.amount_aed),
        "points_redeemed": order.points_redeemed,
        "points_value": _money(order.points_redeemed * rules.point_value_aed),
        "points_earned": points_earned, "payment_ref": payment.provider_payment_id,
        "paid_at": paid_at, "in_review": order.status == "needs_review",
    }, order.id, user.id)


def queue_verify_email(session: Session, user: User, verify_url: str) -> None:
    queue_email(session, "verify_email", user.email,
                {"name": user.name or "there", "verify_url": verify_url,
                 "hours": get_settings().verify_email_hours}, None, user.id)


# ------------------------------------------------------------------ sending (worker)

def send_queued(session: Session, payload: dict, final_attempt: bool) -> str:
    """Send one queued email (the worker's send_email job). Commits the log status.
    Raises on failure so the job is retried; on the final attempt the log is marked failed."""
    log = session.get(EmailLog, payload["email_log_id"])
    if log is None:
        raise LookupError("email_log row missing")
    if log.status == "sent":
        return log.provider_id or ""  # already sent (job re-run after a crash): don't send twice
    subject, page, text = render(log.template, payload["context"])
    try:
        provider_id = get_email_provider().send(log.to_email, subject, page, text, log.template)
    except Exception as e:
        log.error = f"{type(e).__name__}: {e}"[:1000]
        if final_attempt:
            log.status = "failed"
        session.commit()
        raise
    log.status, log.provider_id, log.subject = "sent", provider_id, subject
    log.error, log.sent_at = None, datetime.now(timezone.utc)
    session.commit()
    return provider_id


__all__ = ["DevProvider", "EmailProvider", "EmailSendError", "get_email_provider",
           "set_email_provider", "render", "queue_email", "send_queued"]
