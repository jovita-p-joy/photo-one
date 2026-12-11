from fastapi.testclient import TestClient

from app import database
from app.main import app

client = TestClient(app)


def test_health_with_real_database():
    # Needs Postgres running and the photo_one database created.
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "database": "ok", "demo_studio": False}


def test_health_reports_database_error(monkeypatch):
    # Simulate an unreachable database without stopping Postgres.
    monkeypatch.setattr(database, "check_database", lambda: False)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "database": "error", "demo_studio": False}


def test_health_reports_demo_studio_mode(monkeypatch):
    # demo_up.ps1 reads this to check the API started in the mode it asked for.
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "demo_studio", True)
    assert client.get("/health").json()["demo_studio"] is True
