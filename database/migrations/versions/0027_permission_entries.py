"""Permissions typed in by HR (no Pocket HRMS permission API): daily.permission_entry and daily.permission_day_status.

Additive only: two new tables, nothing existing is touched (no batch rebuild, no foreign keys).

Revision ID: 0027
Revises: 0026
Create Date: 2026-11-30
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def _s() -> str | None:
    return None if op.get_bind().dialect.name == "sqlite" else "daily"


def upgrade() -> None:
    op.create_table(
        "permission_entry",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("report_date", sa.Date(), nullable=False),
        sa.Column("employee_code", sa.String(50), nullable=False),
        sa.Column("start", sa.String(5), nullable=False),
        sa.Column("end", sa.String(5), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("entered_by", sa.String(100), nullable=False),
        sa.Column("entered_at", sa.DateTime(timezone=True), nullable=False),
        schema=_s(),
    )
    op.create_index("ix_permission_entry_date", "permission_entry", ["report_date"], schema=_s())
    op.create_table(
        "permission_day_status",
        sa.Column("report_date", sa.Date(), primary_key=True),
        sa.Column("complete", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_by", sa.String(100), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        schema=_s(),
    )


def downgrade() -> None:
    op.drop_table("permission_day_status", schema=_s())
    op.drop_index("ix_permission_entry_date", "permission_entry", schema=_s())
    op.drop_table("permission_entry", schema=_s())
