"""Where emails go: a file on disk (development) or Brevo (production)."""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

import httpx

from app.config import get_settings


class EmailSendError(Exception):
    pass


class EmailProvider(Protocol):
    name: str

    def send(self, to: str, subject: str, html: str, text: str, tag: str) -> str:
        """Send one email; returns the provider's message id. Raises EmailSendError."""
        ...


class DevProvider:
    """Writes each email to <folder>/<time>_<template>_<id>.html (+ .txt): open it in a browser."""
    name = "dev"

    def __init__(self, folder: Path | str):
        self.folder = Path(folder)

    def send(self, to: str, subject: str, html: str, text: str, tag: str) -> str:
        self.folder.mkdir(parents=True, exist_ok=True)
        msg_id = uuid.uuid4().hex[:12]
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        base = self.folder / f"{stamp}_{re.sub(r'[^a-z_]', '', tag)}_{msg_id}"
        # The headers go in an HTML comment so the file still opens as a normal page.
        head = f"<!-- To: {to}\n     Subject: {subject} -->\n"
        base.with_suffix(".html").write_text(head + html, encoding="utf-8")
        base.with_suffix(".txt").write_text(f"To: {to}\nSubject: {subject}\n\n{text}", encoding="utf-8")
        return f"dev-{msg_id}"


class BrevoProvider:
    """Brevo transactional email API (https://developers.brevo.com/reference/sendtransacemail)."""
    name = "brevo"
    URL = "https://api.brevo.com/v3/smtp/email"

    def __init__(self, api_key: str, sender_email: str, sender_name: str,
                 client: httpx.Client | None = None):
        if not api_key:
            raise ValueError("BREVO_API_KEY is not set")
        self.api_key, self.sender = api_key, {"email": sender_email, "name": sender_name}
        self.client = client or httpx.Client(timeout=15)

    def send(self, to: str, subject: str, html: str, text: str, tag: str) -> str:
        try:
            r = self.client.post(self.URL, headers={"api-key": self.api_key, "accept": "application/json"},
                                 json={"sender": self.sender, "to": [{"email": to}], "subject": subject,
                                       "htmlContent": html, "textContent": text, "tags": [tag]})
        except httpx.HTTPError as e:
            raise EmailSendError(f"Brevo unreachable: {e}") from e
        if r.status_code >= 300:
            raise EmailSendError(f"Brevo {r.status_code}: {r.text[:300]}")
        return str(r.json().get("messageId", ""))


_provider: EmailProvider | None = None


def get_email_provider() -> EmailProvider:
    """The configured provider (EMAIL_PROVIDER in .env); tests replace it with set_email_provider."""
    global _provider
    if _provider is None:
        s = get_settings()
        if s.email_provider == "brevo":
            _provider = BrevoProvider(s.brevo_api_key, s.email_from, s.email_from_name)
        elif s.email_provider == "dev":
            _provider = DevProvider(s.storage_dir / "emails")
        else:
            raise ValueError(f"Unknown EMAIL_PROVIDER {s.email_provider!r} (use 'dev' or 'brevo')")
    return _provider


def set_email_provider(provider: EmailProvider | None) -> None:
    global _provider
    _provider = provider
