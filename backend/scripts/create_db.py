"""Create the database named in DATABASE_URL if it does not exist.

Run from backend/:  python scripts/create_db.py
"""
import sys
from pathlib import Path

# Make `app` importable when running this file directly.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg  # noqa: E402
from psycopg import sql  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app.config import get_settings  # noqa: E402


def main() -> None:
    url = make_url(get_settings().database_url)
    db_name = url.database

    # Connect to the built-in "postgres" database; we can't connect to one that doesn't exist yet.
    # autocommit is required because CREATE DATABASE cannot run inside a transaction.
    with psycopg.connect(
        host=url.host or "localhost",
        port=url.port or 5432,
        user=url.username,
        password=url.password,
        dbname="postgres",
        autocommit=True,
    ) as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (db_name,)
        ).fetchone()
        if exists:
            print(f'Database "{db_name}" already exists.')
            return
        # sql.Identifier quotes the name safely (identifiers can't be bound parameters).
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
        print(f'Database "{db_name}" created.')


if __name__ == "__main__":
    main()
