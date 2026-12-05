"""Audit log: one row per admin action (who, what, when, before/after), written in the SAME
transaction as the change itself, so there is never a change without its audit row (or an
audit row for a change that rolled back)."""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from app.models import AuditLog, Order, User


def to_json(x: object) -> object:
    # Decimals, dates and UUIDs become strings so the value fits in JSONB.
    return None if x is None else json.loads(json.dumps(x, default=str))


def audit(session: Session, admin: User, action: str, target_type: str, target_id: object,
          before: object = None, after: object = None, note: str | None = None) -> None:
    session.add(AuditLog(admin_id=admin.id, action=action, target_type=target_type,
                         target_id=str(target_id), before=to_json(before), after=to_json(after),
                         note=note))


def order_snapshot(order: Order) -> dict:
    """The order fields admin actions change, for before/after."""
    return {"status": order.status, "verdict": order.verdict,
            "paid_at": order.paid_at.isoformat() if order.paid_at else None,
            "released_at": order.released_at.isoformat() if order.released_at else None,
            "points_redeemed": order.points_redeemed, "amount_due_aed": str(order.amount_due_aed)}
