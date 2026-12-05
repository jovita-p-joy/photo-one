"""Payment webhooks (the ONLY way an order becomes paid) and the reward points balance."""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.database import SessionLocal, get_session
from app.deps import registered_user
from app.models import User
from app.payments import WebhookError, get_provider
from app.services import points, settings_store
from app.services.settings_store import RewardRules
from app.services.payments import WebhookRejected, process_webhook

router = APIRouter(tags=["payments"])


def _process(provider_name: str, headers: dict[str, str], body: bytes) -> dict:
    try:
        provider = get_provider(provider_name)
    except WebhookError as e:
        raise WebhookRejected(404, str(e))
    with SessionLocal() as session:
        return process_webhook(session, provider, headers, body)


@router.post("/api/payments/webhook/{provider}")
async def webhook(provider: str, request: Request) -> dict:
    # The signature is over the RAW bytes, so read them before anything parses the body.
    body = await request.body()
    headers = {k.lower(): v for k, v in request.headers.items()}
    try:
        # Database work is blocking: run it in the thread pool, not on the event loop.
        return await run_in_threadpool(_process, provider, headers, body)
    except WebhookRejected as e:
        raise HTTPException(e.status, e.detail)


class LedgerEntryOut(BaseModel):
    delta: int
    reason: str
    order_id: uuid.UUID | None
    created_at: datetime


class PointsOut(BaseModel):
    balance: int
    history: list[LedgerEntryOut]
    # The redeem rules, so the pay page can show "you pay X AED" before checkout. The server
    # still decides at checkout (too_many_points carries the real max).
    point_value_aed: Decimal
    max_redeem_pct: int


@router.get("/api/me/points", response_model=PointsOut)
def my_points(session: Session = Depends(get_session),
              user: User = Depends(registered_user)) -> PointsOut:
    rules: RewardRules = settings_store.get(session, "reward_rules")
    return PointsOut(balance=points.balance(session, user.id),
                     point_value_aed=rules.point_value_aed, max_redeem_pct=rules.max_redeem_pct,
                     history=[LedgerEntryOut(delta=e.delta, reason=e.reason, order_id=e.order_id,
                                             created_at=e.created_at)
                              for e in points.history(session, user.id)])
