"""Payment providers behind one interface (base.PaymentProvider).

    mock   our own /mock-pay page + HMAC-signed webhook: the whole flow works with no account
    ziina  the real provider: stub until we have test keys (see ziina.py)

The provider is chosen by PAYMENT_PROVIDER in .env; tests replace it with set_provider().
"""
from __future__ import annotations

from app.config import get_settings
from app.payments.base import CheckoutSession, PaymentEvent, PaymentProvider, WebhookError

_provider: PaymentProvider | None = None


def get_provider(name: str | None = None) -> PaymentProvider:
    """The active provider, or a specific one by name (for its webhook URL)."""
    global _provider
    active = _provider
    if active is None:
        active = _provider = _make(get_settings().payment_provider)
    if name is None or name == active.name:
        return active
    raise WebhookError(f"provider {name!r} is not active")


def set_provider(provider: PaymentProvider | None) -> None:
    global _provider
    _provider = provider


def _make(name: str) -> PaymentProvider:
    if name == "mock":
        from app.payments.mock import MockProvider
        return MockProvider()
    if name == "ziina":
        from app.payments.ziina import ZiinaProvider
        return ZiinaProvider()
    raise ValueError(f"Unknown PAYMENT_PROVIDER {name!r} (use 'mock' or 'ziina')")


__all__ = ["CheckoutSession", "PaymentEvent", "PaymentProvider", "WebhookError",
           "get_provider", "set_provider"]
