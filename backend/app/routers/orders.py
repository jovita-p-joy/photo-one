"""Orders: create (guest or account), read, history, the file list (signed URLs), checkout,
and the download page linked from the "ready to download" email."""
from __future__ import annotations

import html
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import emails, signing
from app.config import get_settings
from app.database import get_session
from app.deps import current_user, load_order_for, optional_user, registered_user
from app.models import Country, DocumentRule, Order, Photo, User
from app.routers.auth import normalise_email
from app.payments import get_provider
from app.security import set_session_cookie
from app.services import settings_store
from app.services.order_flow import is_released, latest_report
from app.services.orders import FINAL_KINDS, PREVIEW_KIND, latest_attempt, output_photos
from app.services.payments import CheckoutError, checkout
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
    points_redeemed: int
    amount_due_aed: Decimal
    verdict: str | None                 # pass | warn | fail of the latest photo (None: not checked yet)
    released: bool                      # final files available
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


class Guide(BaseModel):
    """Head-size guide lines for one output, as fractions of its height (0 = top, 1 = bottom).
    The head top must lie in [top_min, top_max]; top / chin are where they were measured."""
    top_min: float
    top_max: float
    top: float
    chin: float


class FilesOut(BaseModel):
    order_status: str
    paid: bool              # the final files are released (paid, and reviewed if needed)
    previews: list[FileOut]
    finals: list[FileOut]   # empty until then
    guides: dict[str, Guide] = {}  # output_id -> guides ({} for photos checked before guides existed)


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
                    points_redeemed=order.points_redeemed, amount_due_aed=order.amount_due_aed,
                    verdict=order.verdict, released=is_released(order), created_at=order.created_at,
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

    # The price is fixed when the order is made (what the customer saw), from the settings table.
    price = settings_store.price_for(session, doc.slug)
    order = Order(user_id=user.id, document_rule_id=doc.id, rule_version=doc.current_version,
                  subject=body.subject, declarations=body.declarations.model_dump(),
                  status="draft", price_aed=price, amount_due_aed=price)
    session.add(order)
    session.flush()
    emails.queue_order_received(session, order)
    session.commit()
    if new_guest:
        # The guest's session: lets them upload, poll and pay for this order from this browser.
        set_session_cookie(response, user.id, user.role, guest=True, token_version=user.token_version or 0)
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
    """Signed URLs: watermarked previews always; final files only once the order is paid and
    released (a WARN photo waits for an admin first)."""
    order = load_order_for(session, user, order_id)
    paid = is_released(order)
    previews = [_file_out(p, "preview") for p in output_photos(session, order.id, (PREVIEW_KIND,))]
    finals = [_file_out(p, "final") for p in output_photos(session, order.id, FINAL_KINDS)] if paid else []
    # From the same (latest) upload as the previews.
    guides = (latest_report(session, order.id) or {}).get("guides") or {}
    response.headers["Cache-Control"] = "no-store"  # URLs expire; never cache the list
    return FilesOut(order_status=order.status, paid=paid, previews=previews, finals=finals,
                    guides=guides)



class CheckoutIn(BaseModel):
    points: int = Field(0, ge=0)   # reward points to use (registered users only)


class CheckoutOut(BaseModel):
    redirect_url: str              # send the browser here to pay
    amount_due_aed: Decimal
    points_redeemed: int
    payment_id: uuid.UUID


@router.post("/{order_id}/checkout", response_model=CheckoutOut)
def start_checkout(order_id: uuid.UUID, body: CheckoutIn | None = None,
                   session: Session = Depends(get_session),
                   user: User = Depends(current_user)) -> CheckoutOut:
    """Start paying. Refused (409, with the customer messages) while the photo's verdict is
    fail. The order becomes paid only when the provider's signed webhook arrives."""
    order = session.get(Order, order_id, with_for_update=True)
    if order is None or order.user_id != user.id:   # only the owner pays (not even an admin)
        raise HTTPException(404, "Order not found.")
    try:
        result = checkout(session, order, user, get_provider(), body.points if body else 0)
    except CheckoutError as e:
        session.rollback()
        raise HTTPException(e.status, e.detail)
    session.commit()
    return CheckoutOut(redirect_url=result.redirect_url, amount_due_aed=result.amount_due_aed,
                       points_redeemed=result.points_redeemed, payment_id=result.payment_id)


@router.get("/{order_id}/download", response_class=HTMLResponse)
def download_page(order_id: uuid.UUID, exp: int = Query(...), sig: str = Query(..., max_length=128),
                  session: Session = Depends(get_session)) -> HTMLResponse:
    """The page the "ready to download" email links to (valid download_link_days). The link
    itself is the permission, like a file URL, but each file on the page gets a FRESH
    5-minute URL, so the actual downloads stay short-lived (CLAUDE.md rule 4)."""
    if not signing.verify(f"download:{order_id}", exp, sig):
        raise HTTPException(403, "This link is invalid or has expired. Open your order to download again.")
    order = session.get(Order, order_id)
    if order is None or not is_released(order):
        raise HTTPException(403, "This order's files are not available.")
    items = "".join(
        f'<li><a href="{html.escape(f.url)}">{html.escape(f.output_id or "file")} ({f.format.upper()}'
        f'{f", {f.width_px}x{f.height_px}px" if f.width_px else ""})</a></li>'
        for f in (_file_out(p, "final") for p in output_photos(session, order.id, FINAL_KINDS)))
    page = (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Your photo</title></head>"
            f"<body style='font-family:Arial,sans-serif;max-width:560px;margin:40px auto;'>"
            f"<h1>Your photo is ready</h1><p>Order #{emails.order_ref(order)}</p><ul>{items}</ul>"
            f"<p style='color:#666;font-size:13px'>These download links work for "
            f"{get_settings().signed_url_ttl_s // 60} minutes; reload this page for new ones.</p>"
            f"</body></html>")
    return HTMLResponse(page, headers={"Cache-Control": "no-store"})