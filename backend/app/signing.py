"""Signed download URLs: HMAC-SHA256 over (file id, expiry time).

    /api/files/{file_id}?exp=<unix seconds>&sig=<hex>

The signature binds the URL to one file and one expiry: changing either breaks it, and an
expired URL is refused even with a valid signature. Uses SIGNING_SECRET, separate from the
JWT key, so a leak of one cannot forge the other.
"""
from __future__ import annotations

import hashlib
import hmac
import time
import uuid

from app.config import get_settings


def _sig(file_id: uuid.UUID | str, exp: int) -> str:
    msg = f"{file_id}.{exp}".encode()
    return hmac.new(get_settings().signing_secret.encode(), msg, hashlib.sha256).hexdigest()


def sign(file_id: uuid.UUID | str, ttl_s: int | None = None, now: float | None = None) -> tuple[int, str]:
    """(exp, sig) for a URL valid for ttl_s seconds (default: signed_url_ttl_s)."""
    ttl = get_settings().signed_url_ttl_s if ttl_s is None else ttl_s
    exp = int((time.time() if now is None else now) + ttl)
    return exp, _sig(file_id, exp)


def verify(file_id: uuid.UUID | str, exp: int, sig: str, now: float | None = None) -> bool:
    if exp < (time.time() if now is None else now):
        return False
    # compare_digest takes the same time however many characters match, so the signature
    # cannot be guessed one character at a time from response timings.
    return hmac.compare_digest(_sig(file_id, exp), sig)
