"""users.token_version: logout revokes the session tokens already issued.

A session is a signed JWT, valid until it expires. Each token now carries the user's
token_version; logout adds 1 to it, so every token issued before (on any device) is refused.

Revision ID: 0004_token_version
Revises: 0003_payment_sessions
Create Date: 2026-12-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004_token_version"
down_revision: Union[str, Sequence[str], None] = "0003_payment_sessions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("token_version", sa.Integer, nullable=False,
                                     server_default=sa.text("0")))


def downgrade() -> None:
    op.drop_column("users", "token_version")
