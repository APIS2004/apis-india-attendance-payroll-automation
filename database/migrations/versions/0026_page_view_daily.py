"""Roadmap step 0: count how often each screen is opened, per day and role (no user id or name).

Additive only: one new table, nothing existing is touched (no batch rebuild, no foreign keys).

Revision ID: 0026
Revises: 0025
Create Date: 2026-11-30
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def _s() -> str | None:
    return None if op.get_bind().dialect.name == "sqlite" else "audit"


def upgrade() -> None:
    op.create_table(
        "page_view_daily",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("slug", sa.String(64), primary_key=True),
        sa.Column("role", sa.String(20), primary_key=True),
        sa.Column("views", sa.Integer(), nullable=False, server_default="0"),
        schema=_s(),
    )


def downgrade() -> None:
    op.drop_table("page_view_daily", schema=_s())
