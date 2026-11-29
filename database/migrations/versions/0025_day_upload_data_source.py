"""Phase P13: Module 1 API mode - where a stored day came from (FILES = uploaded Attendance Summary, API = Pocket HRMS).

Additive only: one column with a default; every existing day is FILES.

Revision ID: 0025
Revises: 0024
Create Date: 2026-11-29
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def _s() -> str | None:
    return None if op.get_bind().dialect.name == "sqlite" else "daily"


def upgrade() -> None:
    with op.batch_alter_table("day_upload", schema=_s()) as b:
        b.add_column(sa.Column("data_source", sa.String(10), nullable=False, server_default="FILES"))


def downgrade() -> None:
    with op.batch_alter_table("day_upload", schema=_s()) as b:
        b.drop_column("data_source")
