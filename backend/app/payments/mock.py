"""MockProvider: a stand-in for Ziina during development.

create_checkout returns /mock-pay/{session}, a page with "Pay" and "Fail" buttons
(app/routers/mock_pay.py). Clicking one builds a webhook body, signs it like a real provider
would (HMAC-SHA256 over the raw body, hex, in a header), and sends it through the SAME
webhook handler as a real provider: signature check, idempotency, amount check, transitions.

The key is derived from SIGNING_SECRET with a fixed label, so it is secret but needs no
extra .env entry, and differs from the key used for download URLs.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from collections.abc import Mapping
from decimal import Decimal

from app.config import get_settings  # signing secret
from app.models import Order, Payment
from app.payments.base import CheckoutSession, PaymentEvent, WebhookError

SIGNATURE_HEADER = "x-mock-signature"


def _key() -> bytes:
    return hashlib.sha256(b"mock-webhook|" + get_settings().signing_secret.encode()).digest()


def sign(body: bytes) -> str:
    return hmac.new(_key(), body, hashlib.sha256).hexdigest()


class MockProvider:
    name = "mock"
    is_test = True

    def create_checkout(self, order: Order, amount_aed: Decimal) -> CheckoutSession:
        session_id = "mock_" + secrets.token_urlsafe(16)
        # Relative on purpose: the site serves /mock-pay through the same origin as /api (Vite
        # proxy in dev, one domain in production), so this works on a laptop and on a phone
        # alike. A real provider (Ziina) returns its own absolute hosted-checkout URL.
        return CheckoutSession(session_id, f"/mock-pay/{session_id}")

    def verify_webhook(self, headers: Mapping[str, str], body: bytes) -> PaymentEvent:
        given = headers.get(SIGNATURE_HEADER, "")
        if not hmac.compare_digest(sign(body), given):
            raise WebhookError("bad signature")
        try:
            data = json.loads(body)
            return PaymentEvent(event_id=str(data["id"]), type=data["type"],
                                session_id=str(data["session_id"]), amount_minor=int(data["amount"]),
                                currency=str(data["currency"]), payload=data)
        except (ValueError, KeyError, TypeError) as e:
            raise WebhookError(f"malformed body: {e}") from e

    def refund(self, payment: Payment) -> None:
        pass  # nothing to call: the mock "bank" always agrees

    # ---- used by the mock pay page and by tests ----
    @staticmethod
    def build_webhook(session_id: str, outcome: str, amount_minor: int, currency: str = "AED",
                      event_id: str | None = None) -> tuple[bytes, dict[str, str]]:
        """(raw body, headers) of a signed webhook. outcome: 'completed' | 'failed'."""
        body = json.dumps({"id": event_id or f"evt_{uuid.uuid4().hex}", "type": f"payment.{outcome}",
                           "session_id": session_id, "amount": amount_minor,
                           "currency": currency}).encode()
        return body, {SIGNATURE_HEADER: sign(body), "content-type": "application/json"}
