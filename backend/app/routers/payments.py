"""Payment webhooks (the ONLY way an order becomes paid) and the reward points balance."""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.database import SessionLocal, get_session
from app.deps import registered_user
from app.models import User
from app.payments import WebhookError, get_provider
from app.services import points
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


@router.get("/api/me/points", response_model=PointsOut)
def my_points(session: Session = Depends(get_session),
              user: User = Depends(registered_user)) -> PointsOut:
    return PointsOut(balance=points.balance(session, user.id),
                     history=[LedgerEntryOut(delta=e.delta, reason=e.reason, order_id=e.order_id,
                                             created_at=e.created_at)
                              for e in points.history(session, user.id)])
