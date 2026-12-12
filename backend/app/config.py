"""App settings, loaded from environment variables or backend/.env.

Every web-layer limit (upload size, rate limits, job retries, URL expiry, preview size) lives
here so it can be changed without touching code. Engine thresholds stay in engine/config.py.
"""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

from engine import config as engine_config

# backend/ folder; resolve .env from here so it works from any working directory.
BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    # e.g. postgresql+psycopg://postgres:secret@localhost:5432/photo_one
    database_url: str
    # "development" enables dev-only helpers. Anything else = production.
    environment: str = "production"

    # ---- Auth ----
    # Long random strings (python -c "import secrets; print(secrets.token_urlsafe(48))").
    # Two different keys: leaking one must not let someone forge the other.
    jwt_secret: str
    signing_secret: str
    session_days: int = 7
    session_cookie_name: str = "session"
    # Secure cookies are only sent over HTTPS. Browsers treat http://localhost as secure,
    # so this can stay True in development too.
    cookie_secure: bool = True
    password_min_length: int = 8
    # Browser origin of the frontend (CORS with cookies needs an exact origin, not "*"); also
    # the base of the links in emails and of the mock pay page's "back to your order" link.
    frontend_origin: str = "http://localhost:5173"

    # ---- Storage ----
    storage_dir: Path = BACKEND_DIR / "storage"

    # ---- Uploads ----
    upload_max_mb: float = 15
    # Decompression-bomb guard: a small file can declare a huge image. Checked from the header
    # before any pixels are decoded. 40 MP covers every phone camera we expect.
    upload_max_pixels: int = 40_000_000
    # Stored originals are re-encoded (to drop all metadata) at this JPEG quality.
    original_jpeg_quality: int = 95

    # ---- Rate limits (in-process sliding window: count per window seconds) ----
    upload_rate_per_ip: int = 10
    upload_rate_per_user: int = 10
    upload_rate_window_s: int = 600
    auth_rate_per_ip: int = 20
    auth_rate_window_s: int = 600
    # Development only (ENVIRONMENT=development): uploads allowed per window, per IP and per
    # user. Trying photos again and again on a laptop (or the e2e tests) hits the production
    # limit above within minutes. 0 = the production limits in development too.
    dev_upload_rate: int = 200

    # ---- Demo studio mode (engine/studio.py) ----
    # True: every photo becomes a 3:4 studio photo: the photo's own framing (face centred),
    # the person on white, a light finish (engine config STUDIO_*). Passport rules are not
    # applied. For DEMOS only: the files are NOT valid for official documents, and the photo
    # report carries a studio_notice saying so.
    demo_studio: bool = False

    # ---- Jobs / worker ----
    job_max_attempts: int = 3
    job_timeout_s: int = 180
    # Extra time before another worker may take over a job whose worker died.
    job_lock_grace_s: int = 60
    # Wait before retry n (1-based); the last value repeats.
    job_retry_backoff_s: list[int] = [10, 60]
    worker_poll_s: float = 1.0
    # Windows only: the worker and its engine process opt out of power throttling (EcoQoS).
    # On battery Windows runs a process whose window is not in front on the slow efficiency
    # cores: a preview took 60-84 s instead of ~9 s (laptop i5-1335U, see docs/DECISIONS.md).
    # False = let Windows decide (saves battery, slow previews). No effect on other systems.
    worker_full_speed: bool = True
    # Final files (after payment / admin approval) are re-made with this background model
    # by a render_final job; empty = no final render, the files made with the preview model
    # (engine BG_MODEL) are released at once. Default: engine/config.py FINAL_BG_MODEL (the 8-bit
    # BiRefNet; if it fails the isnet files are released, see app/worker.py render_final).
    final_bg_model: str = engine_config.FINAL_BG_MODEL
    # The final render is slow (8-bit BiRefNet ~1.5-2 min on a laptop CPU, plus ~40 s to load):
    # its own timeout, so the photo-check timeout above stays short. On timeout or any error
    # the preview-model files are released instead (see app/worker.py).
    final_job_timeout_s: int = 600
    # Keep the final model loaded in the worker's engine process between jobs (faster next
    # final, but it holds several GB). Off: it is freed after each final render.
    final_model_keep_loaded: bool = False

    # ---- Files ----
    signed_url_ttl_s: int = 300
    # Large enough to judge the photo (zoomable in the browser); still watermarked across the
    # face, so the size does not make it usable (see DECISIONS.md "Larger, lighter preview").
    preview_max_px: int = 1000
    preview_jpeg_quality: int = 75
    watermark_text: str = "PREVIEW · Photo One"

    # ---- Public URLs (links inside emails and payment redirects must be absolute) ----
    public_api_url: str = "http://127.0.0.1:8000"

    # ---- Payments ----
    # "mock": our own /mock-pay page + signed webhook (development). "ziina": the real provider
    # (stub until we have keys). Prices, points and review policy are in the settings TABLE.
    payment_provider: str = "mock"
    ziina_api_key: str = ""
    ziina_webhook_secret: str = ""

    # ---- Email ----
    # "dev": each email is written as an HTML file to storage/emails/ (open it in a browser).
    # "brevo": sent through the Brevo transactional API.
    email_provider: str = "dev"
    brevo_api_key: str = ""
    email_from: str = "no-reply@photo-one.example"
    email_from_name: str = "Photo One"
    # Email verification links are valid this long.
    verify_email_hours: int = 48

    @property
    def upload_max_bytes(self) -> int:
        return int(self.upload_max_mb * 1024 * 1024)

    @property
    def is_development(self) -> bool:
        return self.environment == "development"

    def upload_rates(self) -> tuple[int, int]:
        """(per IP, per user) uploads per upload_rate_window_s: the production limits, raised
        to dev_upload_rate in development."""
        if self.is_development and self.dev_upload_rate:
            return (max(self.upload_rate_per_ip, self.dev_upload_rate),
                    max(self.upload_rate_per_user, self.dev_upload_rate))
        return self.upload_rate_per_ip, self.upload_rate_per_user


@lru_cache
def get_settings() -> Settings:
    # Cached so .env is read once per process.
    return Settings()
