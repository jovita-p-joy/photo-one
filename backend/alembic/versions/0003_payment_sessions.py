"""Any open session of an unpaid order can pay it; extra payments are flagged for refund.

- payments.points_redeemed: the points THIS checkout session used (sessions of one order can
  differ, so the order takes the terms of the session that was actually paid)
- payments.needs_refund: money received that could not be applied (the order was already
  paid, or cannot be paid right now): shown in the admin queue until refunded

Revision ID: 0003_payment_sessions
Revises: 0002_payments_emails_admin
Create Date: 2026-12-05
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003_payment_sessions"
down_revision: Union[str, Sequence[str], None] = "0002_payments_emails_admin"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("payments", sa.Column("points_redeemed", sa.Integer, nullable=False,
                                        server_default=sa.text("0")))
    op.add_column("payments", sa.Column("needs_refund", sa.Boolean, nullable=False,
                                        server_default=sa.text("false")))
    # Partial index: the admin queue looks for the few payments still waiting for a refund.
    op.create_index("idx_payments_needs_refund", "payments", ["order_id"],
                    postgresql_where=sa.text("needs_refund"))


def downgrade() -> None:
    op.drop_index("idx_payments_needs_refund", table_name="payments")
    op.drop_column("payments", "needs_refund")
    op.drop_column("payments", "points_redeemed")
