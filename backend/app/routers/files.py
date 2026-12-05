"""Serves stored files to holders of a valid signed URL (see app/signing.py).

No session is needed: the signed URL itself is the permission, and it expires in minutes.
It is only handed out by GET /api/orders/{id}/files to the order's owner (or an admin).
The payment rule is checked again here, so even a URL issued by mistake cannot download a
final file of an unpaid (or not yet released, or refunded) order.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app import signing
from app.database import get_session
from app.models import Order, Photo
from app.services.order_flow import is_released
from app.services.orders import FINAL_KINDS, PREVIEW_KIND
from app.storage import CONTENT_TYPES, get_storage

router = APIRouter(prefix="/api/files", tags=["files"])

FORBIDDEN = "This link is invalid or has expired."


@router.get("/{file_id}")
def download(file_id: uuid.UUID, exp: int = Query(...), sig: str = Query(..., max_length=128),
             session: Session = Depends(get_session)) -> Response:
    if not signing.verify(file_id, exp, sig):
        raise HTTPException(403, FORBIDDEN)
    photo = session.get(Photo, file_id)
    if photo is None or photo.deleted_at is not None:
        raise HTTPException(404, "File not found.")
    if photo.kind in FINAL_KINDS:
        order = session.get(Order, photo.order_id)
        if order is None or not is_released(order):
            raise HTTPException(403, "This file is available after payment.")
    elif photo.kind != PREVIEW_KIND:
        # Originals, masks and debug overlays are never served through customer links.
        raise HTTPException(403, FORBIDDEN)
    try:
        data = get_storage().open(photo.storage_key)
    except FileNotFoundError:
        raise HTTPException(404, "File not found.")
    name = f"photo-one-{photo.output_id or photo.kind}{'-preview' if photo.kind == PREVIEW_KIND else ''}.{photo.format}"
    # Previews display in the page (<img>); final files download.
    disposition = "inline" if photo.kind == PREVIEW_KIND else "attachment"
    return Response(data, media_type=CONTENT_TYPES.get(photo.format, "application/octet-stream"),
                    headers={
                        # private: no shared cache (CDN/proxy) may keep a copy; no-store: nor the browser
                        "Cache-Control": "private, no-store",
                        "Content-Disposition": f'{disposition}; filename="{name}"',
                        "X-Content-Type-Options": "nosniff",
                    })
