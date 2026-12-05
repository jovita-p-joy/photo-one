"""Admin-editable business settings, stored in the `settings` table (key -> JSONB value).

Each key has a pydantic type and a default in code. A missing row means "use the default", so
a fresh database works without seeding and tests start from known values.

    prices                       AED per document (placeholder values until the client sets them)
    reward_rules                 how points are earned and redeemed
    review_warn_before_release   paid orders with a WARN verdict wait for an admin
    download_link_days           how long the link in the "ready to download" email works

Technical limits (upload size, job retries...) stay in app/config.py (.env); engine thresholds
stay in engine/config.py. This table is only for things the business changes at runtime.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy.orm import Session

from app.models import Setting

Money = Annotated[Decimal, Field(gt=0, max_digits=8, decimal_places=2)]


class Prices(BaseModel):
    model_config = ConfigDict(extra="forbid")
    default: Money                                     # any document without its own price
    by_document: dict[str, Money] = {}                 # slug -> price


class RewardRules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Points earned per AED actually paid (rounded down). 1 = 35 AED paid -> 35 points.
    earn_per_aed: Annotated[Decimal, Field(ge=0, max_digits=6, decimal_places=2)]
    # What one point is worth at checkout.
    point_value_aed: Annotated[Decimal, Field(gt=0, max_digits=6, decimal_places=2)]
    # At most this share of the price can be paid with points (so a payment is always > 0).
    max_redeem_pct: Annotated[int, Field(ge=0, le=90)]


SCHEMAS: dict[str, Any] = {
    "prices": Prices,
    "reward_rules": RewardRules,
    "review_warn_before_release": bool,
    "download_link_days": Annotated[int, Field(ge=1, le=30)],
}

DEFAULTS: dict[str, Any] = {
    "prices": {"default": "35.00", "by_document": {}},
    "reward_rules": {"earn_per_aed": "1", "point_value_aed": "0.10", "max_redeem_pct": 50},
    "review_warn_before_release": True,
    "download_link_days": 7,
}

_adapters = {key: TypeAdapter(t) for key, t in SCHEMAS.items()}


class SettingError(ValueError):
    pass


def parse(key: str, value: Any) -> Any:
    """Validate a raw JSON value for `key` (pydantic ValidationError if invalid)."""
    if key not in _adapters:
        raise SettingError(f"Unknown setting: {key}")
    return _adapters[key].validate_python(value)


def to_json(key: str, value: Any) -> Any:
    return _adapters[key].dump_python(value, mode="json")


def raw(session: Session, key: str) -> Any:
    """The stored JSON value, or the default."""
    row = session.get(Setting, key)
    return row.value if row is not None else DEFAULTS[key]


def get(session: Session, key: str) -> Any:
    """The typed value (e.g. a Prices object)."""
    return parse(key, raw(session, key))


def put(session: Session, key: str, value: Any, admin_id: uuid.UUID | None) -> Any:
    """Validate and store (caller commits). Returns the stored JSON value."""
    data = to_json(key, parse(key, value))
    row = session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=data, updated_by=admin_id))
    else:
        row.value, row.updated_by, row.updated_at = data, admin_id, datetime.now(timezone.utc)
    return data


def price_for(session: Session, slug: str) -> Decimal:
    prices: Prices = get(session, "prices")
    return prices.by_document.get(slug, prices.default)
