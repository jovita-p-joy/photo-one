from fastapi.testclient import TestClient

from app import database
from app.main import app

client = TestClient(app)


def test_health_with_real_database():
    # Needs Postgres running and the photo_one database created.
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "database": "ok"}


def test_health_reports_database_error(monkeypatch):
    # Simulate an unreachable database without stopping Postgres.
    monkeypatch.setattr(database, "check_database", lambda: False)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "database": "error"}
