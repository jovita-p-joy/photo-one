"""db/schema.sql, the Alembic migration and the SQLAlchemy models must describe the same schema.

compare_metadata lists every difference (missing table/column/index, other type, nullability,
server default) between a live database and the models: it must be empty for
  1. the test database built by `alembic upgrade head`, and
  2. a scratch database built by running schema.sql.
"""
from pathlib import Path

import psycopg
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine

from conftest import TEST_URL, _main_url, ensure_database

from app.models import Base

SCHEMA_SQL = Path(__file__).resolve().parent.parent / "db" / "schema.sql"


def diff(url: str) -> list:
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            ctx = MigrationContext.configure(conn, opts={"compare_type": True,
                                                         "compare_server_default": True})
            return [d for d in compare_metadata(ctx, Base.metadata)
                    # alembic_version is Alembic's own bookkeeping table, not in the models
                    if not (d[0] == "remove_table" and d[1].name == "alembic_version")]
    finally:
        engine.dispose()


def test_migration_matches_models(migrated):
    assert diff(TEST_URL) == []


def test_schema_sql_matches_models():
    name = f"{_main_url.database}_schema_check"
    ensure_database(name, fresh=True)
    url = _main_url.set(database=name)
    with psycopg.connect(host=url.host or "localhost", port=url.port or 5432, user=url.username,
                         password=url.password, dbname=name, autocommit=True) as conn:
        conn.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
    assert diff(url.render_as_string(hide_password=False)) == []
