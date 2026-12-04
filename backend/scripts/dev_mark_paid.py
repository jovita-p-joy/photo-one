"""DEVELOPMENT ONLY: mark an order as paid, to try the final downloads before payments exist.

Run from backend\\:  python scripts\\dev_mark_paid.py <order_id>

Refuses unless ENVIRONMENT=development in .env. In the real app an order becomes paid only
through the verified Ziina webhook (part 10).
"""
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.services.orders import mark_order_paid  # noqa: E402


def main(argv: list[str]) -> int:
    if get_settings().environment != "development":
        print("Refused: only allowed when ENVIRONMENT=development.")
        return 1
    if len(argv) != 1:
        print("Usage: python scripts\\dev_mark_paid.py <order_id>")
        return 2
    with SessionLocal() as s:
        mark_order_paid(s, uuid.UUID(argv[0]))
    print(f"Order {argv[0]} marked paid (development only).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
