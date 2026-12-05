"""Order helpers shared by routers, the worker, tests and scripts."""
from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Photo

# Kinds the customer may download only once the order is paid AND released. Previews are
# always allowed; originals, masks and debug overlays are never served to customers.
FINAL_KINDS = ("processed", "print_sheet")
PREVIEW_KIND = "preview_watermarked"

# Order statuses in which a (new) photo may be uploaded.
UPLOADABLE = ("draft", "reupload_requested", "ready_for_payment", "payment_failed")


def latest_attempt(session: Session, order_id: uuid.UUID) -> int | None:
    """The newest upload attempt number of an order (None before the first upload)."""
    return session.scalar(select(func.max(Photo.attempt)).where(
        Photo.order_id == order_id, Photo.kind == "original"))


def output_photos(session: Session, order_id: uuid.UUID, kinds: tuple[str, ...]) -> list[Photo]:
    """Non-deleted photos of the given kinds from the latest attempt, in a stable order."""
    attempt = latest_attempt(session, order_id)
    if attempt is None:
        return []
    return list(session.scalars(
        select(Photo).where(Photo.order_id == order_id, Photo.attempt == attempt,
                            Photo.kind.in_(kinds), Photo.deleted_at.is_(None))
        .order_by(Photo.kind, Photo.output_id, Photo.format)))

