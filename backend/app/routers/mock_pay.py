"""The mock payment page (PAYMENT_PROVIDER=mock only): /mock-pay/{session}.

It plays the provider's hosted checkout. "Pay" / "Fail" build a webhook body, sign it with the
mock key and hand it to the SAME process_webhook() a real provider's call goes through, so the
signature check, idempotency, amount check and transitions are all exercised. (In-process
rather than an HTTP call to ourselves: a single `uvicorn --reload` worker would deadlock
waiting for its own response.)
"""
from __future__ import annotations

import html

from fastapi import APIRouter, Form, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from app.database import SessionLocal
from app.models import DocumentRule, Order, Payment
from app.payments import get_provider
from app.payments.base import to_minor
from app.payments.mock import MockProvider
from app.services.payments import WebhookRejected, process_webhook

router = APIRouter(prefix="/mock-pay", tags=["mock-pay"], include_in_schema=False)

STYLE = ("font-family:Arial,sans-serif;max-width:420px;margin:60px auto;padding:24px;"
         "border:1px solid #ddd;border-radius:10px;")
BTN = "padding:10px 22px;border:0;border-radius:6px;color:#fff;font-size:15px;cursor:pointer;"


def _mock() -> MockProvider:
    provider = get_provider()
    if not isinstance(provider, MockProvider):
        raise HTTPException(404, "Not found")  # the page does not exist with a real provider
    return provider


# Payment statuses with nothing left to do on this page (no Pay / Fail buttons).
FINISHED = {
    "completed": "This payment is complete.",
    "failed": "This payment failed. Start a new checkout from your order to try again.",
    "refunded": "This payment was refunded.",
}


def _back(order_id) -> str:
    # Relative: this page is reached through the website's own origin (see MockProvider), so
    # the order page is on the same host, whichever address the customer used (laptop, phone).
    return f"/orders/{order_id}"


def _page(body: str) -> HTMLResponse:
    return HTMLResponse(f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>Mock payment</title>"
                        f"</head><body><div style='{STYLE}'>{body}</div></body></html>",
                        headers={"Cache-Control": "no-store"})


@router.get("/{session_id}", response_class=HTMLResponse)
def mock_pay_page(session_id: str) -> HTMLResponse:
    _mock()
    with SessionLocal() as s:
        payment = s.scalar(select(Payment).where(Payment.provider == "mock",
                                                 Payment.provider_payment_id == session_id))
        if payment is None:
            raise HTTPException(404, "Unknown payment session")
        order = s.get(Order, payment.order_id)
        doc = s.get(DocumentRule, order.document_rule_id)
        sid = html.escape(session_id)
        head = (f"<p style='color:#b45309;font-weight:bold'>TEST MODE: no real money</p>"
                f"<h2>Pay AED {payment.amount_aed:.2f}</h2>"
                f"<p>{html.escape(doc.name)} photo, order #{str(order.id)[:8].upper()}</p>"
                f"<p style='color:#666'>Payment status: {payment.status}</p>")
        if payment.status in FINISHED:
            # Like a real hosted checkout: a finished payment cannot be paid or failed again.
            return _page(head + f"<p>{FINISHED[payment.status]}</p>"
                         f"<p><a href='{html.escape(_back(order.id))}'>Back to your order</a></p>")
        note = ("<p style='color:#666;font-size:13px'>A newer checkout replaced this one. Paying "
                "here still works (an old tab the customer kept open).</p>"
                if payment.status == "cancelled" else "")
        return _page(
            head + note +
            f"<form method='post' action='/mock-pay/{sid}' style='display:inline'>"
            f"<input type='hidden' name='outcome' value='completed'>"
            f"<button style='{BTN}background:#15803d'>Pay</button></form> "
            f"<form method='post' action='/mock-pay/{sid}' style='display:inline'>"
            f"<input type='hidden' name='outcome' value='failed'>"
            f"<button style='{BTN}background:#b91c1c'>Fail</button></form>")


@router.post("/{session_id}", response_class=HTMLResponse)
def mock_pay_submit(session_id: str, outcome: str = Form(...)) -> HTMLResponse:
    provider = _mock()
    if outcome not in ("completed", "failed"):
        raise HTTPException(422, "outcome must be completed or failed")
    with SessionLocal() as s:
        payment = s.scalar(select(Payment).where(Payment.provider == "mock",
                                                 Payment.provider_payment_id == session_id))
        if payment is None:
            raise HTTPException(404, "Unknown payment session")
        order_id, amount = payment.order_id, to_minor(payment.amount_aed)
    body, headers = provider.build_webhook(session_id, outcome, amount)
    with SessionLocal() as s:
        try:
            result = process_webhook(s, provider, headers, body)["result"]
        except WebhookRejected as e:
            result = f"rejected: {e.detail}"
        status = s.get(Order, order_id).status
    back = _back(order_id)
    return _page(f"<h2>{'Payment done' if outcome == 'completed' else 'Payment failed'}</h2>"
                 f"<p>Webhook result: <code>{html.escape(result)}</code></p>"
                 f"<p>Order status: <strong>{html.escape(status)}</strong></p>"
                 f"<p><a href='{html.escape(back)}'>Back to your order</a></p>")
