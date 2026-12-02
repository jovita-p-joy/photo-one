"""FastAPI entry point: `uvicorn app.main:app --reload`."""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import database
from app.routers import rules as rules_router
from engine import rules


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Load and validate every country rule file once. A bad file raises
    # RulesError here, so the server refuses to start rather than serve wrong rules.
    rules.init_rules()
    yield


app = FastAPI(title="Photo One API", lifespan=lifespan)
app.include_router(rules_router.router)


@app.get("/health")
def health() -> dict[str, str]:
    # Looked up via the module so tests can monkeypatch database.check_database.
    db_ok = database.check_database()
    return {"status": "ok", "database": "ok" if db_ok else "error"}
