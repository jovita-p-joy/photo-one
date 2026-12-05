"""Create (or reset) the e2e test's admin account, so the test can approve a photo in review.

The happy-path photo gets a WARN verdict, and WARN photos are checked by a person after
payment before the files are released. The test plays that person through the admin API.

Run with the backend's Python from frontend\\ (playwright's global setup does this):
    set E2E_ADMIN_EMAIL / E2E_ADMIN_PASSWORD, then
    ..\\backend\\.venv\\Scripts\\python.exe e2e\\ensure_admin.py
The password comes from the environment (never argv: process lists show arguments). It is a
new random one each test run. Only for the development database.
"""
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))
os.chdir(BACKEND)  # the backend reads its .env from here

from app.config import get_settings  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.models import User  # noqa: E402
from app.routers.auth import find_registered, normalise_email  # noqa: E402
from app.security import hash_password  # noqa: E402

if get_settings().environment == "production":
    sys.exit("refusing to create a test admin in production")

email = normalise_email(os.environ["E2E_ADMIN_EMAIL"])
password = os.environ["E2E_ADMIN_PASSWORD"]
with SessionLocal() as s:
    user = find_registered(s, email)
    if user is None:
        user = User(email=email, name="E2E admin", is_guest=False)  # same fields as scripts/create_admin.py
        s.add(user)
    user.role = "admin"
    user.password_hash = hash_password(password)
    s.commit()
print(f"admin ready: {email}")
