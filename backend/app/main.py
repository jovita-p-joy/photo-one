"""FastAPI entry point: `uvicorn app.main:app --reload`."""
from fastapi import FastAPI

from app import database

app = FastAPI(title="Photo One API")


@app.get("/health")
def health() -> dict[str, str]:
    # Looked up via the module so tests can monkeypatch database.check_database.
    db_ok = database.check_database()
    return {"status": "ok", "database": "ok" if db_ok else "error"}
