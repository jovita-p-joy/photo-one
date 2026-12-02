"""Database engine shared by the app."""
from sqlalchemy import create_engine, text

from app.config import get_settings

engine = create_engine(
    get_settings().database_url,
    pool_pre_ping=True,  # drop dead pooled connections instead of failing a request
    connect_args={"connect_timeout": 3},  # fail fast if Postgres is down
)


def check_database() -> bool:
    """Return True if we can open a connection and run a trivial query."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
