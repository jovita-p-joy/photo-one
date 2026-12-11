"""FastAPI entry point: `uvicorn app.main:app --reload`."""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import database
from app.config import get_settings
from app.routers import admin as admin_router
from app.routers import auth as auth_router
from app.routers import files as files_router
from app.routers import mock_pay as mock_pay_router
from app.routers import orders as orders_router
from app.routers import payments as payments_router
from app.routers import photos as photos_router
from app.routers import rules as rules_router
from engine import rules


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Load and validate every country rule file once. A bad file raises
    # RulesError here, so the server refuses to start rather than serve wrong rules.
    rules.init_rules()
    # Copy them into the database (orders reference these rows). Skipped if Postgres is down,
    # so /health can still report the problem.
    if database.check_database():
        from app.services.rules_sync import refresh_cache, sync_rules

        with database.SessionLocal() as session:
            sync_rules(session)
            refresh_cache(session)  # rules an admin edited: the database version wins
    yield


app = FastAPI(title="Photo One API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().frontend_origin],
    allow_credentials=True,  # the browser sends the session cookie on cross-origin calls
    allow_methods=["GET", "POST", "PUT"],  # PUT: admin edits (rules, settings)
    allow_headers=["Content-Type"],
)


@app.middleware("http")
async def reject_oversized_uploads(request: Request, call_next):
    """Refuse an upload by its declared size BEFORE the multipart body is read and spooled.
    (clean_upload checks the real size too; a reverse proxy limit is the outer guard.)"""
    if request.url.path == "/api/photos" and request.method == "POST":
        length = request.headers.get("content-length")
        limit = get_settings().upload_max_bytes + 64 * 1024  # room for the multipart framing
        if length and length.isdigit() and int(length) > limit:
            mb = get_settings().upload_max_mb
            return JSONResponse({"detail": f"The file is too large. The maximum is {mb:g} MB."}, 413)
    return await call_next(request)


app.include_router(rules_router.router)
app.include_router(auth_router.router)
app.include_router(orders_router.router)
app.include_router(photos_router.router)
app.include_router(files_router.router)
app.include_router(payments_router.router)
app.include_router(mock_pay_router.router)  # answers 404 unless PAYMENT_PROVIDER=mock
app.include_router(admin_router.router)


@app.get("/health")
def health() -> dict[str, str | bool]:
    # Looked up via the module so tests can monkeypatch database.check_database.
    db_ok = database.check_database()
    # demo_studio: lets scripts/demo_up.ps1 check the API really started in the mode asked for.
    return {"status": "ok", "database": "ok" if db_ok else "error",
            "demo_studio": get_settings().demo_studio}
