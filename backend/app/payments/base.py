"""The payment provider interface and the provider-neutral event it produces."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Protocol

from app.models import Order, Payment


class WebhookError(Exception):
    """The webhook cannot be trusted or understood (bad signature, malformed body)."""


@dataclass(frozen=True)
class CheckoutSession:
    session_id: str      # provider's id for this payment attempt (payments.provider_payment_id)
    redirect_url: str    # where the customer's browser goes to pay


@dataclass(frozen=True)
class PaymentEvent:
    event_id: str                                   # unique per delivery-worthy event (idempotency key)
    type: Literal["payment.completed", "payment.failed"]
    session_id: str
    amount_minor: int                               # fils (1 AED = 100 fils), as providers send it
    currency: str
    payload: dict                                   # the whole body, stored in webhook_events


def to_minor(amount_aed: Decimal) -> int:
    return int((amount_aed * 100).to_integral_value())


class PaymentProvider(Protocol):
    name: str          # 'mock' | 'ziina' (payments.provider, webhook URL)
    is_test: bool

    def create_checkout(self, order: Order, amount_aed: Decimal) -> CheckoutSession:
        """Start a payment for `amount_aed`; returns where to send the customer."""
        ...

    def verify_webhook(self, headers: Mapping[str, str], body: bytes) -> PaymentEvent:
        """Check the signature over the RAW body, then parse it. WebhookError if not genuine."""
        ...

    def refund(self, payment: Payment) -> None:
        """Refund a completed payment in full (raises on failure)."""
        ...
