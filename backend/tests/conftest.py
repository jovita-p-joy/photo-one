"""Shared test setup.

Database tests use a SEPARATE database, "<your db>_test" (e.g. photo_one_test), created if
missing and migrated with Alembic, so tests never touch your real data. DATABASE_URL is
switched before `app` is imported (app.database builds its engine at import time).
Engine-only tests don't use any of the DB fixtures, so they still run without Postgres.
"""
from __future__ import annotations

import io
import os

import psycopg
import pytest
from psycopg import sql
from sqlalchemy.engine import make_url

from app.config import Settings, get_settings

# ---- point the app at the test database (before app.database is imported anywhere) ----
_main_url = make_url(Settings().database_url)
TEST_DB = f"{_main_url.database}_test"
TEST_URL = _main_url.set(database=TEST_DB).render_as_string(hide_password=False)
os.environ["DATABASE_URL"] = TEST_URL
# No final render by default (orders are released at payment, as before part 15); the
# render_final tests switch it on with the final_render fixture.
os.environ["FINAL_BG_MODEL"] = ""
# Normal (document) mode, whatever backend\.env says for the demo; studio tests switch it on.
os.environ["DEMO_STUDIO"] = "false"
# Tests run with the production limits (backend\.env usually says development, which raises
# the upload rate limit); tests of development behaviour switch it on themselves.
os.environ["ENVIRONMENT"] = "test"
get_settings.cache_clear()


def admin_connect(url) -> psycopg.Connection:
    """Connection to the built-in "postgres" database (to create/drop databases)."""
    return psycopg.connect(host=url.host or "localhost", port=url.port or 5432, user=url.username,
                           password=url.password, dbname="postgres", autocommit=True)


def ensure_database(name: str, fresh: bool = False) -> None:
    with admin_connect(_main_url) as conn:
        if fresh:
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


def alembic_config(url: str):
    from pathlib import Path

    from alembic.config import Config

    backend = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))  # configparser escapes %
    return cfg


@pytest.fixture(scope="session")
def migrated():
    """Test database at the latest migration, with the rule files synced into it."""
    from alembic import command

    from engine import rules

    ensure_database(TEST_DB)
    command.upgrade(alembic_config(TEST_URL), "head")
    rules.init_rules()
    from app.database import SessionLocal
    from app.services.rules_sync import sync_rules

    with SessionLocal() as s:
        sync_rules(s)
    yield


# Tables emptied before each DB test (countries / document rules stay: they come from the
# rule files). DELETE, not TRUNCATE: TRUNCATE users would also need document_rules (FK).
_CLEAN = ["audit_log", "email_log", "settings", "reward_ledger", "reviews", "webhook_events",
          "payments", "jobs", "validation_results", "photos", "orders", "users"]


@pytest.fixture
def db(migrated, tmp_path):
    """Empty tables, files stored in a temp folder, rate limits reset, the mock payment
    provider, and emails written to tmp_path/emails (DevProvider)."""
    from sqlalchemy import text

    from app.database import engine
    from app.emails import DevProvider, set_email_provider
    from app.payments import set_provider
    from app.payments.mock import MockProvider
    from app.ratelimit import limiter
    from app.storage import LocalStorage, set_storage

    with engine.begin() as conn:
        # Admin-edited rule rows point at users (updated_by / changed_by): hand them back to
        # the files first (test_admin restores the rule content itself).
        conn.execute(text("UPDATE document_rules SET updated_by = NULL"))
        conn.execute(text("UPDATE document_rule_versions SET changed_by = NULL"))
        for t in _CLEAN:
            conn.execute(text(f"DELETE FROM {t}"))
    limiter.reset()
    storage = LocalStorage(tmp_path / "storage")
    set_storage(storage)
    set_provider(MockProvider())
    set_email_provider(DevProvider(tmp_path / "emails"))
    yield storage
    set_storage(None)
    set_provider(None)
    set_email_provider(None)


@pytest.fixture
def emails_dir(db, tmp_path):
    return tmp_path / "emails"


@pytest.fixture
def make_client(db):
    """Factory: a new TestClient = a new browser (own cookie jar). https so Secure cookies
    are sent back, as a real browser would on https/localhost."""
    from fastapi.testclient import TestClient

    from app.main import app

    clients = []

    def _make():
        c = TestClient(app, base_url="https://testserver")
        clients.append(c)
        return c

    yield _make
    for c in clients:
        c.close()


@pytest.fixture
def client(make_client):
    return make_client()


# ---- helpers ----

def a_document() -> tuple[str, str]:
    """(country_code, slug) of the first document in the rule files."""
    from engine import rules

    c = rules.get_countries()[0]
    return c.country_code, c.documents[0].slug


def create_order(client, email: str | None = "guest@example.com", **extra) -> dict:
    code, slug = a_document()
    body = {"country_code": code, "document_slug": slug, **extra}
    if email is not None:
        body["email"] = email
    r = client.post("/api/orders", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def register(client, email: str, password: str = "correct horse 1") -> dict:
    r = client.post("/api/auth/register", json={"name": "Test", "email": email,
                                                "mobile": "+971500000000", "password": password})
    assert r.status_code == 201, r.text
    return r.json()


def jpeg_bytes(w: int = 64, h: int = 48, noise: bool = False, **save_kw) -> bytes:
    import numpy as np
    from PIL import Image

    rng = np.random.default_rng(0)
    arr = (rng.integers(0, 256, (h, w, 3)) if noise else np.full((h, w, 3), 128)).astype("uint8")
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="JPEG", quality=95, **save_kw)
    return buf.getvalue()


def upload(client, order_id: str, data: bytes, filename: str = "photo.jpg",
           content_type: str = "image/jpeg"):
    return client.post("/api/photos", data={"order_id": order_id},
                       files={"file": (filename, data, content_type)})


# ---- jobs, payments, admin ----

PHOTO = ("process_photo",)   # run_once(..., PHOTO): only photo jobs (emails are queued too)


def process(compute) -> None:
    """Run the queued photo job with a fake engine (tests/test_jobs.fake_compute)."""
    from app.worker import InlineExecutor, run_once

    assert run_once(InlineExecutor(), compute, PHOTO) is True


def send_emails() -> int:
    """Run every queued email job; returns how many ran."""
    from app.worker import InlineExecutor, run_once

    n = 0
    while run_once(InlineExecutor(), job_types=("send_email",)):
        n += 1
    return n


def webhook(client, session_id: str, outcome: str = "completed", amount_minor: int | None = None,
            currency: str = "AED", event_id: str | None = None):
    """POST a correctly signed mock webhook (amount defaults to the payment's own amount)."""
    from sqlalchemy import select

    from app.database import SessionLocal
    from app.models import Payment
    from app.payments.base import to_minor
    from app.payments.mock import MockProvider

    if amount_minor is None:
        with SessionLocal() as s:
            p = s.scalar(select(Payment).where(Payment.provider_payment_id == session_id))
            amount_minor = to_minor(p.amount_aed)
    body, headers = MockProvider.build_webhook(session_id, outcome, amount_minor, currency, event_id)
    return client.post("/api/payments/webhook/mock", content=body, headers=headers)


def checkout(client, order_id: str, points: int = 0) -> dict:
    r = client.post(f"/api/orders/{order_id}/checkout", json={"points": points})
    assert r.status_code == 200, r.text
    return r.json()


def session_of(redirect_url: str) -> str:
    return redirect_url.rsplit("/", 1)[1]


def pay(client, order_id: str, points: int = 0) -> dict:
    """Checkout + a signed 'completed' webhook: the only way an order becomes paid."""
    co = checkout(client, order_id, points)
    r = webhook(client, session_of(co["redirect_url"]))
    assert r.status_code == 200 and r.json()["result"] == "paid", r.text
    return co


def make_admin(make_client, email: str = "admin@example.com", password: str = "admin pass 123"):
    """A client logged in as an admin (created directly in the database)."""
    from app.database import SessionLocal
    from app.models import User
    from app.security import hash_password

    with SessionLocal() as s:
        s.add(User(name="Admin", email=email, password_hash=hash_password(password), role="admin"))
        s.commit()
    c = make_client()
    r = c.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return c


@pytest.fixture
def admin(make_client):
    return make_admin(make_client)
