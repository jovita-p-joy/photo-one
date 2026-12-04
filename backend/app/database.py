"""Database engine and sessions shared by the API, the worker and the scripts."""
from collections.abc import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings

engine = create_engine(
    get_settings().database_url,
    pool_pre_ping=True,  # drop dead pooled connections instead of failing a request
    connect_args={"connect_timeout": 3},  # fail fast if Postgres is down
)

# expire_on_commit=False: objects stay readable after commit (we return them in responses).
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_session() -> Iterator[Session]:
    """FastAPI dependency: one session per request, always closed (rolled back if not committed)."""
    with SessionLocal() as session:
        yield session


def check_database() -> bool:
    """Return True if we can open a connection and run a trivial query."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
