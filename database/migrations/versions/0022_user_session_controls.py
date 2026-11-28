"""Lightweight user management: forced password change, session revocation, password change time.

Additive only (three columns with defaults on security.app_user).

Revision ID: 0022
Revises: 0021
Create Date: 2026-11-28
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def _s() -> str | None:
    return None if op.get_bind().dialect.name == "sqlite" else "security"


def upgrade() -> None:
    with op.batch_alter_table("app_user", schema=_s()) as b:
        b.add_column(sa.Column("must_change_password", sa.Boolean(), nullable=False, server_default=sa.false()))
        b.add_column(sa.Column("session_version", sa.Integer(), nullable=False, server_default="0"))
        b.add_column(sa.Column("password_changed_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    with op.batch_alter_table("app_user", schema=_s()) as b:
        b.drop_column("password_changed_at")
        b.drop_column("session_version")
        b.drop_column("must_change_password")
