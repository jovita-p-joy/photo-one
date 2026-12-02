"""App settings, loaded from environment variables or backend/.env."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ folder; resolve .env from here so it works from any working directory.
BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    # e.g. postgresql+psycopg://postgres:secret@localhost:5432/photo_one
    database_url: str


@lru_cache
def get_settings() -> Settings:
    # Cached so .env is read once per process.
    return Settings()
