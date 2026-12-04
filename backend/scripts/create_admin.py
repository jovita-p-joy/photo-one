"""Create an admin account, or make an existing account an admin.

Run from backend\\:  python scripts\\create_admin.py admin@example.com

The password is typed at a hidden prompt (getpass), twice. It is never accepted as a
command-line argument (those end up in shell history and process lists) and never printed
or logged; only its argon2 hash is stored.
"""
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.models import User  # noqa: E402
from app.routers.auth import find_registered, normalise_email  # noqa: E402
from app.security import hash_password  # noqa: E402


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("Usage: python scripts\\create_admin.py <email>")
        return 2
    try:
        email = normalise_email(argv[0])
    except ValueError as e:
        print(e)
        return 2

    password = getpass.getpass("Password: ")
    if len(password) < get_settings().password_min_length:
        print(f"Password too short (at least {get_settings().password_min_length} characters).")
        return 1
    if getpass.getpass("Repeat password: ") != password:
        print("Passwords do not match.")
        return 1

    with SessionLocal() as s:
        user = find_registered(s, email)
        if user is None:
            s.add(User(name=email.split("@")[0], email=email, password_hash=hash_password(password),
                       role="admin", is_guest=False))
            action = "created"
        else:
            user.role = "admin"
            user.password_hash = hash_password(password)
            action = "updated (now admin, password changed)"
        s.commit()
    print(f"Admin {email} {action}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
