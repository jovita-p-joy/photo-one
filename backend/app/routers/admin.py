"""Admin API (role 'admin' only: every route, via the router-level dependency).

    review queue      paid WARN orders waiting before their files are released, and orders
                      with a payment flagged "needs refund" (money we could not apply)
    orders            list with filters, detail (checks, debug image, outputs), approve /
                      reject (retake email) / mock refund (reverses points)
    documents         rules: list, view with versions, edit (validated, new version, cache refreshed)
    settings          prices, points, review policy
    audit             every action above, with who / when / before / after
    stats             dashboard counts for the admin's local "today"
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import String, cast, exists, func, or_, select
from sqlalchemy.orm import Session

from app.database import get_session
from app.deps import require_admin
from app.emails import queue_retake
from app.models import (AuditLog, Country, DocumentRule, DocumentRuleVersion, EmailLog, Order, Payment,
                        Photo, Review, RewardLedger, User, ValidationResult)
from app.payments import WebhookError, get_provider
from app.services import jobs, order_flow, points, settings_store
from app.services.audit import audit, order_snapshot
from app.services.orders import latest_attempt
from app.services.rules_sync import rule_json
from app.storage import CONTENT_TYPES, get_storage
from engine import rules
from engine.rules import Document

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)])


# ------------------------------------------------------------------ orders: shapes

class OrderRow(BaseModel):
    id: uuid.UUID
    status: str
    verdict: str | None
    document_slug: str
    document_name: str
    customer_email: str
    customer_is_guest: bool
    price_aed: Decimal
    amount_due_aed: Decimal
    points_redeemed: int
    created_at: datetime
    paid_at: datetime | None
    released_at: datetime | None
    needs_refund: bool   # a payment of this order was received but not applied: refund it


class OrderList(BaseModel):
    total: int
    items: list[OrderRow]


# True for an order with a payment waiting for a refund (see services/payments.process_webhook).
NEEDS_REFUND = exists().where(Payment.order_id == Order.id, Payment.needs_refund.is_(True))


def _rows(session: Session, query) -> list[OrderRow]:
    out = []
    for order, doc, user, needs_refund in session.execute(query):
        out.append(OrderRow(id=order.id, status=order.status, verdict=order.verdict, document_slug=doc.slug,
                            document_name=doc.name, customer_email=user.email,
                            customer_is_guest=user.is_guest, price_aed=order.price_aed,
                            amount_due_aed=order.amount_due_aed, points_redeemed=order.points_redeemed,
                            created_at=order.created_at, paid_at=order.paid_at,
                            released_at=order.released_at, needs_refund=needs_refund))
    return out


def _base_query():
    return (select(Order, DocumentRule, User, NEEDS_REFUND.label("needs_refund"))
            .join(DocumentRule, DocumentRule.id == Order.document_rule_id)
            .join(User, User.id == Order.user_id))


# ------------------------------------------------------------------ orders: lists

@router.get("/review-queue", response_model=OrderList)
def review_queue(session: Session = Depends(get_session)) -> OrderList:
    """Orders waiting for an admin: paid WARN photos to review, and payments to refund
    (needs_refund). Oldest first (first come, first served)."""
    items = _rows(session, _base_query().where(or_(Order.status == "needs_review", NEEDS_REFUND))
                  .order_by(Order.paid_at.nulls_last(), Order.created_at))
    return OrderList(total=len(items), items=items)


# The browser sends its offset from UTC in minutes (Dubai = 240), so "today" and the date
# filters mean the admin's own calendar days. An offset instead of a zone name: zoneinfo needs
# the extra tzdata package on Windows, and an admin page only needs "this day where I am".
TzOffset = Query(0, ge=-14 * 60, le=14 * 60, description="minutes east of UTC")


def _day_start(day: date, tz_offset_min: int) -> datetime:
    """UTC instant of local midnight at the start of `day`."""
    return datetime.combine(day, time.min, timezone(timedelta(minutes=tz_offset_min))).astimezone(timezone.utc)


@router.get("/orders", response_model=OrderList)
def list_orders(status: str | None = None, document: str | None = None, verdict: str | None = None,
                date_from: date | None = None, date_to: date | None = None, needs_refund: bool | None = None,
                q: str | None = Query(None, max_length=200), tz_offset_min: int = TzOffset,
                limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                session: Session = Depends(get_session)) -> OrderList:
    """Newest first. date_from / date_to are inclusive local days (tz_offset_min; UTC by default)
    on the creation date. q: part of the customer's email, or the start of the order id."""
    q_ = _base_query()
    if status:
        q_ = q_.where(Order.status == status)
    if document:
        q_ = q_.where(DocumentRule.slug == document)
    if verdict:
        q_ = q_.where(Order.verdict == verdict)
    if needs_refund is not None:
        q_ = q_.where(NEEDS_REFUND if needs_refund else ~NEEDS_REFUND)
    if date_from:
        q_ = q_.where(Order.created_at >= _day_start(date_from, tz_offset_min))
    if date_to:
        q_ = q_.where(Order.created_at < _day_start(date_to + timedelta(days=1), tz_offset_min))
    if q and q.strip():
        # escape LIKE wildcards so "a_b" or "50%" are matched literally
        term = q.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        q_ = q_.where(or_(func.lower(User.email).like(f"%{term}%", escape="\\"),
                          cast(Order.id, String).like(f"{term}%", escape="\\")))
    total = session.scalar(select(func.count()).select_from(q_.subquery()))
    items = _rows(session, q_.order_by(Order.created_at.desc()).limit(limit).offset(offset))
    return OrderList(total=total, items=items)


# ------------------------------------------------------------------ dashboard

@router.get("/stats")
def stats(tz_offset_min: int = TzOffset, session: Session = Depends(get_session)) -> dict:
    """Dashboard numbers. "Today" is the admin's local day (tz_offset_min)."""
    local_now = order_flow.now().astimezone(timezone(timedelta(minutes=tz_offset_min)))
    day = local_now.date()
    start, end = _day_start(day, tz_offset_min), _day_start(day + timedelta(days=1), tz_offset_min)
    orders_today = session.scalar(select(func.count(Order.id))
                                  .where(Order.created_at >= start, Order.created_at < end))
    waiting = session.scalar(select(func.count(Order.id))
                             .where(or_(Order.status == "needs_review", NEEDS_REFUND)))
    # FAIL photos still waiting for a retake (an admin may override some of them)
    failed = session.scalar(select(func.count(Order.id))
                            .where(Order.verdict == "fail", Order.status == "reupload_requested"))
    # Money actually kept: completed payments applied to their order (not the ones to refund).
    kept = (select(func.coalesce(func.sum(Payment.amount_aed), 0))
            .join(Order, Order.id == Payment.order_id)
            .where(Payment.status == "completed", Payment.needs_refund.is_(False)))
    paid_total = session.scalar(kept)
    paid_today = session.scalar(kept.where(Order.paid_at >= start, Order.paid_at < end))
    return {"day": day, "orders_today": orders_today, "waiting_review": waiting, "failed_photos": failed,
            "paid_today_aed": str(paid_today), "paid_total_aed": str(paid_total)}


# ------------------------------------------------------------------ orders: detail

def _load(session: Session, order_id: uuid.UUID, lock: bool = False) -> Order:
    order = session.get(Order, order_id, with_for_update=lock)
    if order is None:
        raise HTTPException(404, "Order not found.")
    return order


def _file(p: Photo) -> dict:
    return {"id": p.id, "kind": p.kind, "output_id": p.output_id, "format": p.format, "attempt": p.attempt,
            "width_px": p.width_px, "height_px": p.height_px, "size_kb": p.size_kb,
            # admin session needed (not a signed link): debug/original are never customer files
            "url": f"/api/admin/files/{p.id}"}


@router.get("/orders/{order_id}")
def order_detail(order_id: uuid.UUID, session: Session = Depends(get_session)) -> dict[str, Any]:
    order = _load(session, order_id)
    doc = session.get(DocumentRule, order.document_rule_id)
    user = session.get(User, order.user_id)
    attempt = latest_attempt(session, order.id)
    files = list(session.scalars(select(Photo).where(Photo.order_id == order.id, Photo.attempt == attempt,
                                                     Photo.deleted_at.is_(None))
                                 .order_by(Photo.kind, Photo.output_id, Photo.format))) if attempt else []
    original = next((p for p in files if p.kind == "original"), None)
    checks = list(session.scalars(select(ValidationResult).where(ValidationResult.photo_id == original.id)
                                  .order_by(ValidationResult.id))) if original else []
    report = order_flow.latest_report(session, order.id)
    return {
        "order": OrderRow(id=order.id, status=order.status, verdict=order.verdict, document_slug=doc.slug,
                          document_name=doc.name, customer_email=user.email, customer_is_guest=user.is_guest,
                          price_aed=order.price_aed, amount_due_aed=order.amount_due_aed,
                          points_redeemed=order.points_redeemed, created_at=order.created_at,
                          paid_at=order.paid_at, released_at=order.released_at,
                          needs_refund=session.scalar(select(exists().where(
                              Payment.order_id == order.id, Payment.needs_refund.is_(True))))
                          ).model_dump(mode="json"),
        "subject": order.subject, "declarations": order.declarations, "rule_version": order.rule_version,
        "attempt": attempt,
        "approved": {"by": original.approved_by, "at": original.approved_at}
                    if original and original.approved_at else None,
        # A FAIL can be overridden only if the engine made outputs (status "preview").
        "can_override_fail": (order.verdict == "fail" and order.status == "reupload_requested"
                              and (report or {}).get("status") == "preview"),
        "report": report,
        "checks": [{"id": c.check_id, "level": c.level, "passed": c.level != "fail", "value": c.value,
                    "threshold": c.threshold, "message_for_user": c.message} for c in checks],
        "files": [_file(p) for p in files],
        "debug_image": next((_file(p)["url"] for p in files if p.kind == "debug"), None),
        "payments": [{"id": p.id, "provider": p.provider, "provider_payment_id": p.provider_payment_id,
                      "amount_aed": str(p.amount_aed), "points_redeemed": p.points_redeemed,
                      "status": p.status, "needs_refund": p.needs_refund, "is_test": p.is_test,
                      "created_at": p.created_at} for p in session.scalars(
                          select(Payment).where(Payment.order_id == order.id).order_by(Payment.created_at))],
        "reviews": [{"decision": r.decision, "note": r.note, "admin_id": r.admin_id, "created_at": r.created_at}
                    for r in session.scalars(select(Review).where(Review.order_id == order.id)
                                             .order_by(Review.created_at))],
        "points": [{"delta": e.delta, "reason": e.reason, "created_at": e.created_at}
                   for e in session.scalars(select(RewardLedger).where(RewardLedger.order_id == order.id)
                                            .order_by(RewardLedger.id))],
        "emails": [{"template": e.template, "to": e.to_email, "status": e.status, "error": e.error,
                    "created_at": e.created_at, "sent_at": e.sent_at}
                   for e in session.scalars(select(EmailLog).where(EmailLog.order_id == order.id)
                                            .order_by(EmailLog.id))],
    }


@router.get("/files/{photo_id}")
def admin_file(photo_id: uuid.UUID, session: Session = Depends(get_session)) -> Response:
    """Any stored file of any order (original, debug overlay, unreleased finals) for review."""
    photo = session.get(Photo, photo_id)
    if photo is None or photo.deleted_at is not None:
        raise HTTPException(404, "File not found.")
    try:
        data = get_storage().open(photo.storage_key)
    except FileNotFoundError:
        raise HTTPException(404, "File not found.")
    return Response(data, media_type=CONTENT_TYPES.get(photo.format, "application/octet-stream"),
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                             "Content-Disposition": f'inline; filename="{photo.kind}-{photo.id}.{photo.format}"'})


# ------------------------------------------------------------------ orders: actions

class NoteIn(BaseModel):
    note: str = Field("", max_length=2000)


def _review(session: Session, order: Order, admin: User, decision: str, note: str) -> None:
    original = order_flow.latest_original(session, order.id)
    session.add(Review(order_id=order.id, photo_id=original.id if original else None, admin_id=admin.id,
                       decision=decision, note=note or None))


@router.post("/orders/{order_id}/approve")
def approve(order_id: uuid.UUID, body: NoteIn, session: Session = Depends(get_session),
            admin: User = Depends(require_admin)) -> dict:
    """needs_review -> released. Or override a FAIL verdict that has outputs (note required):
    the photo is re-processed with force_final so its final files are made, then the customer
    can pay (and gets the files at once: an admin already looked)."""
    order = _load(session, order_id, lock=True)
    before = order_snapshot(order)
    note = body.note.strip()
    if order.status == "needs_review":
        order_flow.release(session, order)
        # "preparing": the final render job runs first and releases the files when done.
        result = "released" if order.released_at else "preparing"
    elif order.verdict == "fail" and order.status == "reupload_requested":
        if not note:
            raise HTTPException(422, "A note is required to override a failed photo: say why it is acceptable.")
        report = order_flow.latest_report(session, order.id) or {}
        if report.get("status") != "preview":
            raise HTTPException(409, "This photo has no usable outputs (the crop failed), so it cannot be "
                                     "approved. Reject it to ask the customer for a new photo.")
        original = order_flow.latest_original(session, order.id)
        original.approved_by, original.approved_at = admin.id, order_flow.now()
        # The re-run makes a complete new set of outputs for this attempt: retire the old set
        # and its check rows so the order shows one set.
        for p in session.scalars(select(Photo).where(Photo.order_id == order.id, Photo.attempt == original.attempt,
                                                     Photo.kind != "original", Photo.deleted_at.is_(None))):
            p.deleted_at = order_flow.now()
        session.query(ValidationResult).filter(ValidationResult.photo_id == original.id).delete()
        order_flow.set_status(order, "processing")
        jobs.enqueue(session, order.id, original.id, payload={"force_final": True})
        result = "reprocessing"
    else:
        raise HTTPException(409, f"Nothing to approve in status {order.status!r} (verdict {order.verdict!r}).")
    _review(session, order, admin, "approved", note)
    audit(session, admin, "order.approve", "order", order.id, before, order_snapshot(order), note or None)
    session.commit()
    return {"result": result, "status": order.status}


@router.post("/orders/{order_id}/reject")
def reject(order_id: uuid.UUID, body: NoteIn, session: Session = Depends(get_session),
           admin: User = Depends(require_admin)) -> dict:
    """Ask the customer for a new photo; the retake email lists the checks and the note."""
    order = _load(session, order_id, lock=True)
    note = body.note.strip()
    if not note:
        raise HTTPException(422, "A note for the customer is required when rejecting.")
    if order.status not in ("needs_review", "ready_for_payment", "reupload_requested"):
        raise HTTPException(409, f"An order in status {order.status!r} cannot be rejected.")
    before = order_snapshot(order)
    order_flow.set_status(order, "reupload_requested")
    messages = order_flow.customer_messages(order_flow.latest_report(session, order.id))
    queue_retake(session, order, messages, note)
    _review(session, order, admin, "rejected", note)
    audit(session, admin, "order.reject", "order", order.id, before, order_snapshot(order), note)
    session.commit()
    return {"result": "retake_requested", "status": order.status}


@router.post("/orders/{order_id}/refund")
def refund(order_id: uuid.UUID, body: NoteIn, session: Session = Depends(get_session),
           admin: User = Depends(require_admin)) -> dict:
    """Refund the payment (mock: no money moves), withdraw the files, reverse the points."""
    order = _load(session, order_id, lock=True)
    # The payment that paid the order (an extra one flagged needs_refund is refunded on its own).
    payment = session.scalar(select(Payment).where(Payment.order_id == order.id, Payment.status == "completed",
                                                   Payment.needs_refund.is_(False))
                             .with_for_update())
    if payment is None or order.status not in ("paid", "needs_review", "reupload_requested"):
        raise HTTPException(409, "Only a paid order can be refunded.")
    try:
        get_provider(payment.provider).refund(payment)
    except WebhookError:
        raise HTTPException(409, f"Payment was made with {payment.provider!r}, which is not the active provider.")
    except NotImplementedError as e:
        raise HTTPException(503, str(e))
    before = order_snapshot(order)
    payment.status, payment.updated_at = "refunded", order_flow.now()
    order_flow.set_status(order, "refunded")
    order.released_at = None
    points.on_refund(session, order)
    audit(session, admin, "order.refund", "order", order.id, before | {"payment": "completed"},
          order_snapshot(order) | {"payment": "refunded"}, body.note.strip() or None)
    session.commit()
    return {"result": "refunded", "status": order.status}


@router.post("/payments/{payment_id}/refund")
def refund_extra_payment(payment_id: uuid.UUID, body: NoteIn, session: Session = Depends(get_session),
                         admin: User = Depends(require_admin)) -> dict:
    """Refund a payment flagged needs_refund (received, never applied to the order). The order
    itself, its files and its points are not touched."""
    payment = session.get(Payment, payment_id, with_for_update=True)
    if payment is None:
        raise HTTPException(404, "Payment not found.")
    if not (payment.needs_refund and payment.status == "completed"):
        raise HTTPException(409, "This payment is not waiting for a refund.")
    try:
        get_provider(payment.provider).refund(payment)
    except WebhookError:
        raise HTTPException(409, f"Payment was made with {payment.provider!r}, which is not the active provider.")
    except NotImplementedError as e:
        raise HTTPException(503, str(e))
    before = {"status": payment.status, "needs_refund": True, "amount_aed": str(payment.amount_aed)}
    payment.status, payment.needs_refund, payment.updated_at = "refunded", False, order_flow.now()
    audit(session, admin, "payment.refund", "payment", payment.id, before,
          {"status": "refunded", "needs_refund": False, "order_id": str(payment.order_id)},
          body.note.strip() or None)
    session.commit()
    return {"result": "refunded", "payment_id": payment.id}


# ------------------------------------------------------------------ documents (rules)

def _doc_or_404(session: Session, slug: str, lock: bool = False) -> DocumentRule:
    q = select(DocumentRule).where(DocumentRule.slug == slug)
    row = session.scalar(q.with_for_update() if lock else q)
    if row is None:
        raise HTTPException(404, "Unknown document.")
    return row


@router.get("/documents")
def list_documents(session: Session = Depends(get_session)) -> list[dict]:
    out = []
    for row, country in session.execute(select(DocumentRule, Country).join(Country, Country.id == DocumentRule.country_id)
                                        .order_by(Country.sort_order, DocumentRule.slug)):
        out.append({"slug": row.slug, "name": row.name, "doc_type": row.doc_type, "country_code": country.code.strip(),
                    "current_version": row.current_version, "needs_confirmation": row.needs_confirmation,
                    "is_active": row.is_active, "edited_by_admin": row.updated_by is not None,
                    "updated_at": row.updated_at, "price_aed": str(settings_store.price_for(session, row.slug))})
    return out


@router.get("/documents/{slug}")
def view_document(slug: str, session: Session = Depends(get_session)) -> dict:
    row = _doc_or_404(session, slug)
    versions = session.scalars(select(DocumentRuleVersion).where(DocumentRuleVersion.document_rule_id == row.id)
                               .order_by(DocumentRuleVersion.version.desc()))
    return {"slug": row.slug, "name": row.name, "current_version": row.current_version, "rule": row.rule,
            "versions": [{"version": v.version, "changed_by": v.changed_by, "change_note": v.change_note,
                          "created_at": v.created_at, "rule": v.rule} for v in versions]}


class RuleEditIn(BaseModel):
    rule: dict
    change_note: str = Field(min_length=3, max_length=500)


def _save_rule(session: Session, row: DocumentRule, doc: Document, admin: User, note: str, action: str) -> dict:
    """Store `doc` as the next version of `row`, audit it, refresh the cache. Shared by edit and restore."""
    data = rule_json(doc)
    if data == row.rule:
        raise HTTPException(400, "Nothing changed.")
    changed = sorted(k for k in set(data) | set(row.rule) if data.get(k) != row.rule.get(k))
    before = {"version": row.current_version, "changed": {k: row.rule.get(k) for k in changed}}
    row.current_version += 1
    row.rule, row.name, row.doc_type = data, doc.name, doc.doc_type
    row.needs_confirmation = bool(doc.to_confirm)
    row.updated_by, row.updated_at = admin.id, order_flow.now()
    session.add(DocumentRuleVersion(document_rule_id=row.id, version=row.current_version, rule=data,
                                    changed_by=admin.id, change_note=note))
    after = {"version": row.current_version, "changed": {k: data.get(k) for k in changed}}
    audit(session, admin, action, "document", row.slug, before, after, note)
    session.commit()
    # This process's cache now; other API processes pick it up at their next start-up
    # (rules_sync.refresh_cache). The worker always reads the order's version from the DB.
    rules.set_document(doc)
    return {"slug": row.slug, "current_version": row.current_version, "changed": changed}


def _validate_rule(raw: dict, slug: str) -> Document:
    try:
        doc = Document.model_validate(raw)
    except ValidationError as e:
        raise HTTPException(422, [{"loc": list(err["loc"]), "msg": err["msg"]} for err in e.errors()])
    if doc.slug != slug:
        raise HTTPException(422, "The rule's slug must stay the same.")
    return doc


@router.put("/documents/{slug}")
def edit_document(slug: str, body: RuleEditIn, session: Session = Depends(get_session),
                  admin: User = Depends(require_admin)) -> dict:
    """Validate against the rule schema (engine.rules.Document, strict), save as a new version,
    refresh the in-memory rules. Orders already made keep their own rule_version."""
    row = _doc_or_404(session, slug, lock=True)
    doc = _validate_rule(body.rule, slug)
    return _save_rule(session, row, doc, admin, body.change_note, "document.edit")


class RestoreIn(BaseModel):
    version: int = Field(ge=1)
    change_note: str = Field("", max_length=500)


@router.post("/documents/{slug}/restore")
def restore_document(slug: str, body: RestoreIn, session: Session = Depends(get_session),
                     admin: User = Depends(require_admin)) -> dict:
    """Bring back an older version's rule. It is saved as a NEW version (history is never
    rewritten), and must still pass today's schema."""
    row = _doc_or_404(session, slug, lock=True)
    old = session.scalar(select(DocumentRuleVersion).where(DocumentRuleVersion.document_rule_id == row.id,
                                                           DocumentRuleVersion.version == body.version))
    if old is None:
        raise HTTPException(404, f"There is no version {body.version}.")
    doc = _validate_rule(old.rule, slug)
    note = body.change_note.strip() or f"Restored version {body.version}"
    return _save_rule(session, row, doc, admin, note, "document.restore")


# ------------------------------------------------------------------ settings

@router.get("/settings")
def get_settings_all(session: Session = Depends(get_session)) -> dict:
    values = {key: settings_store.raw(session, key) for key in settings_store.SCHEMAS}
    slugs = session.scalars(select(DocumentRule.slug).order_by(DocumentRule.slug))
    return {"values": values,
            "effective_prices": {s: str(settings_store.price_for(session, s)) for s in slugs}}


class SettingIn(BaseModel):
    value: Any


@router.put("/settings/{key}")
def put_setting(key: str, body: SettingIn, session: Session = Depends(get_session),
                admin: User = Depends(require_admin)) -> dict:
    if key not in settings_store.SCHEMAS:
        raise HTTPException(404, f"Unknown setting: {key}")
    before = settings_store.raw(session, key)
    try:
        after = settings_store.put(session, key, body.value, admin.id)
    except ValidationError as e:
        raise HTTPException(422, [{"loc": list(err["loc"]), "msg": err["msg"]} for err in e.errors()])
    audit(session, admin, "setting.edit", "setting", key, before, after)
    session.commit()
    return {"key": key, "value": after}


# ------------------------------------------------------------------ audit log

@router.get("/audit")
def audit_log(target_type: str | None = None, target_id: str | None = None,
              limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
              session: Session = Depends(get_session)) -> list[dict]:
    q = select(AuditLog, User.email).join(User, User.id == AuditLog.admin_id)
    if target_type:
        q = q.where(AuditLog.target_type == target_type)
    if target_id:
        q = q.where(AuditLog.target_id == target_id)
    rows = session.execute(q.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit).offset(offset))
    return [{"id": a.id, "admin_email": email, "action": a.action, "target_type": a.target_type,
             "target_id": a.target_id, "before": a.before, "after": a.after, "note": a.note,
             "created_at": a.created_at} for a, email in rows]
