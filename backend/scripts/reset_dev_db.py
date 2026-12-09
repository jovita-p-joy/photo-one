"""Drop and re-create the DEVELOPMENT database, and delete the local order files and emails.

Run through scripts\\reset_dev_db.ps1 (which also asks first, runs the migrations and offers
to create an admin). Refuses unless ENVIRONMENT=development and the database is on this
machine (localhost / 127.0.0.1): this can never wipe a server's data by mistake.

    python scripts/reset_dev_db.py --yes [--keep-files]
"""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg  # noqa: E402
from psycopg import sql  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app.config import get_settings  # noqa: E402

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def main(argv: list[str]) -> int:
    s = get_settings()
    url = make_url(s.database_url)
    if not s.is_development:
        print(f"Refused: ENVIRONMENT is '{s.environment}', not 'development'.")
        return 1
    if (url.host or "localhost") not in LOCAL_HOSTS:
        print(f"Refused: the database is on '{url.host}', not this machine.")
        return 1
    if "--yes" not in argv:
        print("Add --yes (or use scripts\\reset_dev_db.ps1, which asks first).")
        return 2

    db = url.database
    # Connect to the built-in "postgres" database (we cannot drop the one we are connected to).
    with psycopg.connect(host=url.host or "localhost", port=url.port or 5432, user=url.username,
                         password=url.password, dbname="postgres", autocommit=True) as conn:
        # WITH (FORCE) (PostgreSQL 13+) closes other connections first: a running API or
        # worker would otherwise block the drop.
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(db)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db)))
    print(f'Database "{db}" dropped and created (empty; run the migrations next).')

    if "--keep-files" in argv:
        return 0
    # Order files and dev emails belong to rows that no longer exist.
    for sub in ("orders", "emails"):
        folder = s.storage_dir / sub
        if folder.is_dir():
            shutil.rmtree(folder)
            print(f"Deleted {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
