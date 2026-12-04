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
_CLEAN = ["email_log", "settings", "reward_ledger", "reviews", "webhook_events", "payments",
          "jobs", "validation_results", "photos", "orders", "users"]


@pytest.fixture
def db(migrated, tmp_path):
    """Empty tables, files stored in a temp folder, rate limits reset."""
    from sqlalchemy import text

    from app.database import engine
    from app.ratelimit import limiter
    from app.storage import LocalStorage, set_storage

    with engine.begin() as conn:
        for t in _CLEAN:
            conn.execute(text(f"DELETE FROM {t}"))
    limiter.reset()
    storage = LocalStorage(tmp_path / "storage")
    set_storage(storage)
    yield storage
    set_storage(None)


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
