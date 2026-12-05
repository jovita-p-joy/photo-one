"""Parts 10-12: payments + points, emails, admin.

- users.email_verified_at              (email verification links guest orders to the account)
- orders.verdict / orders.released_at   (checkout gate; final files only after release)
- photos.approved_by / approved_at      (admin override of a FAIL verdict, on the original photo)
- order_status += 'refunded', photo_kind += 'debug'
- jobs.order_id nullable + jobs.payload (email jobs: not every email belongs to an order)
- email_log: user_id, subject, error, sent_at
- audit_log (every admin action)
- document_rules.price_aed dropped: prices live in the settings table ('prices')

Revision ID: 0002_payments_emails_admin
Revises: 0001_initial
Create Date: 2026-12-04
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0002_payments_emails_admin"
down_revision: Union[str, Sequence[str], None] = "0001_initial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def ts(name: str, nullable: bool = True, default_now: bool = False):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable,
                     server_default=sa.func.now() if default_now else None)


def upgrade() -> None:
    # New enum values. Postgres allows ADD VALUE inside a transaction as long as the new value
    # is not USED in that same transaction (nothing below uses them).
    op.execute("ALTER TYPE order_status ADD VALUE IF NOT EXISTS 'refunded'")
    op.execute("ALTER TYPE photo_kind ADD VALUE IF NOT EXISTS 'debug'")

    op.add_column("users", ts("email_verified_at"))

    op.add_column("orders", sa.Column("verdict", pg.ENUM(name="check_level", create_type=False)))
    op.add_column("orders", ts("released_at"))

    op.add_column("photos", sa.Column("approved_by", sa.Uuid, sa.ForeignKey("users.id")))
    op.add_column("photos", ts("approved_at"))

    op.alter_column("jobs", "order_id", existing_type=sa.Uuid, nullable=True)
    op.add_column("jobs", sa.Column("payload", pg.JSONB))

    op.add_column("email_log", sa.Column("user_id", sa.Uuid, sa.ForeignKey("users.id", ondelete="SET NULL")))
    op.add_column("email_log", sa.Column("subject", sa.Text))
    op.add_column("email_log", sa.Column("error", sa.Text))
    op.add_column("email_log", ts("sent_at"))

    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("admin_id", sa.Uuid, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("action", sa.Text, nullable=False),
        sa.Column("target_type", sa.Text, nullable=False),
        sa.Column("target_id", sa.Text, nullable=False),
        sa.Column("before", pg.JSONB),
        sa.Column("after", pg.JSONB),
        sa.Column("note", sa.Text),
        ts("created_at", nullable=False, default_now=True),
    )
    op.create_index("idx_audit_created", "audit_log", ["created_at"])

    op.drop_column("document_rules", "price_aed")


def downgrade() -> None:
    op.add_column("document_rules", sa.Column("price_aed", sa.Numeric(10, 2), nullable=False,
                                              server_default=sa.text("0")))
    op.drop_index("idx_audit_created", table_name="audit_log")
    op.drop_table("audit_log")
    for col in ("sent_at", "error", "subject", "user_id"):
        op.drop_column("email_log", col)
    op.drop_column("jobs", "payload")
    op.execute("DELETE FROM jobs WHERE order_id IS NULL")
    op.alter_column("jobs", "order_id", existing_type=sa.Uuid, nullable=False)
    op.drop_column("photos", "approved_at")
    op.drop_column("photos", "approved_by")
    op.drop_column("orders", "released_at")
    op.drop_column("orders", "verdict")
    op.drop_column("users", "email_verified_at")
    # Enum values cannot be removed in Postgres without recreating the type; 'refunded' and
    # 'debug' stay (unused) after a downgrade.
