"""ZiinaProvider: STUB. Not active until we have Ziina test keys (PAYMENT_PROVIDER=ziina).

What it will do (to be checked against Ziina's API docs when the keys arrive):
- create_checkout: POST a payment intent (amount in fils, currency AED, success/cancel URLs,
  test mode) with `Authorization: Bearer ZIINA_API_KEY`; return its id and redirect URL.
- verify_webhook: HMAC-SHA256 of the raw body with ZIINA_WEBHOOK_SECRET, compared in constant
  time with the signature header; then map Ziina's event to PaymentEvent.
- refund: POST a refund for the payment intent.
Until then every call that would talk to Ziina raises NotImplementedError, so nothing can
pretend to have taken a payment.
"""
from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping
from decimal import Decimal

from app.config import get_settings
from app.models import Order, Payment
from app.payments.base import CheckoutSession, PaymentEvent, WebhookError

NOT_READY = "Ziina is not set up yet (waiting for API keys). Use PAYMENT_PROVIDER=mock."


class ZiinaProvider:
    name = "ziina"
    is_test = True  # test mode until the client goes live

    def __init__(self) -> None:
        s = get_settings()
        self.api_key = s.ziina_api_key
        self.webhook_secret = s.ziina_webhook_secret

    def create_checkout(self, order: Order, amount_aed: Decimal) -> CheckoutSession:
        raise NotImplementedError(NOT_READY)

    def verify_webhook(self, headers: Mapping[str, str], body: bytes) -> PaymentEvent:
        if not self.webhook_secret:
            raise WebhookError(NOT_READY)
        expected = hmac.new(self.webhook_secret.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, headers.get("x-hmac-signature", "")):
            raise WebhookError("bad signature")
        raise NotImplementedError("Ziina event mapping: to do when keys arrive")

    def refund(self, payment: Payment) -> None:
        raise NotImplementedError(NOT_READY)
