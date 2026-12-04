"""Orders: create (guest or account), read, history, and the file list (signed URLs)."""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_session
from app.deps import current_user, load_order_for, optional_user, registered_user
from app.models import Country, DocumentRule, Order, Photo, User
from app.routers.auth import normalise_email
from app.security import set_session_cookie
from app.services.orders import FINAL_KINDS, PREVIEW_KIND, latest_attempt, output_photos
from app.storage import get_storage

router = APIRouter(prefix="/api/orders", tags=["orders"])


class Declarations(BaseModel):
    """What the customer tells us about the photo. Same keys as the rules'
    declaration_reminders; unknown keys are refused (422) so typos don't vanish silently."""
    model_config = ConfigDict(extra="forbid")
    religious_head_covering: bool = False
    medical_head_covering: bool = False
    medical_glasses: bool = False
    wheelchair: bool = False


class OrderIn(BaseModel):
    country_code: str
    document_slug: str
    subject: Literal["adult", "child", "infant"] = "adult"
    declarations: Declarations = Declarations()
    email: str | None = None  # required for guests (no session); ignored when logged in


class OrderOut(BaseModel):
    id: uuid.UUID
    status: str
    country_code: str
    document_slug: str
    document_name: str
    subject: str
    declarations: dict
    price_aed: Decimal
    amount_due_aed: Decimal
    created_at: datetime
    paid_at: datetime | None
    latest_photo_id: uuid.UUID | None   # poll GET /api/photos/{id} for the processing result


class FileOut(BaseModel):
    id: uuid.UUID
    kind: Literal["preview", "final"]
    output_id: str | None
    format: str
    width_px: int | None
    height_px: int | None
    url: str          # signed, short-lived; relative to the API origin
    expires_in_s: int


class FilesOut(BaseModel):
    order_status: str
    paid: bool
    previews: list[FileOut]
    finals: list[FileOut]   # empty until the order is paid


def order_out(session: Session, order: Order) -> OrderOut:
    doc = session.get(DocumentRule, order.document_rule_id)
    country = session.get(Country, doc.country_id)
    attempt = latest_attempt(session, order.id)
    photo_id = None
    if attempt is not None:
        photo_id = session.scalar(select(Photo.id).where(
            Photo.order_id == order.id, Photo.kind == "original", Photo.attempt == attempt))
    return OrderOut(id=order.id, status=order.status, country_code=country.code.strip(),
                    document_slug=doc.slug, document_name=doc.name, subject=order.subject,
                    declarations=order.declarations, price_aed=order.price_aed,
                    amount_due_aed=order.amount_due_aed, created_at=order.created_at,
                    paid_at=order.paid_at, latest_photo_id=photo_id)


@router.post("", response_model=OrderOut, status_code=201)
def create_order(body: OrderIn, response: Response, session: Session = Depends(get_session),
                 user: User | None = Depends(optional_user)) -> OrderOut:
    code = body.country_code.strip().upper()
    doc = session.scalar(select(DocumentRule).join(Country, Country.id == DocumentRule.country_id)
                         .where(DocumentRule.slug == body.document_slug, Country.code == code,
                                DocumentRule.is_active.is_(True), Country.is_active.is_(True)))
    if doc is None:
        raise HTTPException(422, "Unknown document for this country.")

    new_guest = False
    if user is None:
        # Guest checkout: an email is enough to go all the way to payment.
        if not body.email:
            raise HTTPException(422, "Enter your email address to continue as a guest.")
        try:
            email = normalise_email(body.email)
        except ValueError as e:
            raise HTTPException(422, str(e))
        user = User(email=email, is_guest=True, role="customer")
        session.add(user)
        session.flush()
        new_guest = True

    order = Order(user_id=user.id, document_rule_id=doc.id, rule_version=doc.current_version,
                  subject=body.subject, declarations=body.declarations.model_dump(),
                  status="draft", price_aed=doc.price_aed, amount_due_aed=doc.price_aed)
    session.add(order)
    session.commit()
    if new_guest:
        # The guest's session: lets them upload, poll and pay for this order from this browser.
        set_session_cookie(response, user.id, user.role, guest=True)
    return order_out(session, order)


@router.get("", response_model=list[OrderOut])
def order_history(session: Session = Depends(get_session),
                  user: User = Depends(registered_user)) -> list[OrderOut]:
    """The account's orders, newest first. Guests get 403 (history needs an account)."""
    orders = session.scalars(select(Order).where(Order.user_id == user.id)
                             .order_by(Order.created_at.desc()))
    return [order_out(session, o) for o in orders]


@router.get("/{order_id}", response_model=OrderOut)
def get_order(order_id: uuid.UUID, session: Session = Depends(get_session),
              user: User = Depends(current_user)) -> OrderOut:
    return order_out(session, load_order_for(session, user, order_id))


def _file_out(p: Photo, kind: Literal["preview", "final"]) -> FileOut:
    ttl = get_settings().signed_url_ttl_s
    return FileOut(id=p.id, kind=kind, output_id=p.output_id, format=p.format, width_px=p.width_px,
                   height_px=p.height_px, url=get_storage().signed_url(p.storage_key, p.id, ttl),
                   expires_in_s=ttl)


@router.get("/{order_id}/files", response_model=FilesOut)
def order_files(order_id: uuid.UUID, response: Response, session: Session = Depends(get_session),
                user: User = Depends(current_user)) -> FilesOut:
    """Signed URLs: watermarked previews always; final files only once the order is paid."""
    order = load_order_for(session, user, order_id)
    paid = order.status == "paid"
    previews = [_file_out(p, "preview") for p in output_photos(session, order.id, (PREVIEW_KIND,))]
    finals = [_file_out(p, "final") for p in output_photos(session, order.id, FINAL_KINDS)] if paid else []
    response.headers["Cache-Control"] = "no-store"  # URLs expire; never cache the list
    return FilesOut(order_status=order.status, paid=paid, previews=previews, finals=finals)

