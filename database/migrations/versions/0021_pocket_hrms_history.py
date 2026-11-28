"""Module 3 data platform: Pocket HRMS change history, "missing since" and per-run details.

Additive only: one new table and two nullable columns. No existing data is changed.

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-28
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def _s() -> str | None:
    return None if op.get_bind().dialect.name == "sqlite" else "daily"


def upgrade() -> None:
    schema = _s()
    op.create_table(
        "pocket_change",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True, autoincrement=True),
        sa.Column("entity", sa.String(12), nullable=False),          # EMPLOYEE | ATTENDANCE
        sa.Column("employee_code", sa.String(50), nullable=False),
        sa.Column("day", sa.Date()),                                  # attendance date (ATTENDANCE only)
        sa.Column("action", sa.String(12), nullable=False),          # NEW | UPDATED | MISSING | RETURNED
        sa.Column("changes", sa.Text()),                              # JSON {field: [old, new]}
        sa.Column("run_id", sa.BigInteger().with_variant(sa.Integer(), "sqlite")),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        schema=schema,
    )
    op.create_index("ix_pocket_change_code", "pocket_change", ["entity", "employee_code"], schema=schema)
    op.create_index("ix_pocket_change_occurred", "pocket_change", ["occurred_at"], schema=schema)
    with op.batch_alter_table("pocket_employee", schema=schema) as b:
        b.add_column(sa.Column("missing_since", sa.Date()))
    with op.batch_alter_table("pocket_sync_run", schema=schema) as b:
        b.add_column(sa.Column("details", sa.Text()))


def downgrade() -> None:
    schema = _s()
    with op.batch_alter_table("pocket_sync_run", schema=schema) as b:
        b.drop_column("details")
    with op.batch_alter_table("pocket_employee", schema=schema) as b:
        b.drop_column("missing_since")
    op.drop_index("ix_pocket_change_occurred", table_name="pocket_change", schema=schema)
    op.drop_index("ix_pocket_change_code", table_name="pocket_change", schema=schema)
    op.drop_table("pocket_change", schema=schema)
