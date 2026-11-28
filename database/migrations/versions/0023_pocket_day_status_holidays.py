"""Phase P11: Pocket HRMS day status (GetAttendance) and holiday calendar (GetHolidays).

Additive only: two new tables. No existing data is changed.

Revision ID: 0023
Revises: 0022
Create Date: 2026-11-29
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def _s() -> str | None:
    return None if op.get_bind().dialect.name == "sqlite" else "daily"


def upgrade() -> None:
    schema = _s()
    big = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
    op.create_table(
        "pocket_day_status",
        sa.Column("id", big, primary_key=True, autoincrement=True),
        sa.Column("employee_code", sa.String(50), nullable=False),
        sa.Column("attendance_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(80)),
        sa.Column("planned_shift", sa.String(120)),
        sa.Column("shift_time", sa.String(40)),
        sa.Column("shift_start", sa.String(5)),
        sa.Column("shift_end", sa.String(5)),
        sa.Column("in_time", sa.String(5)),
        sa.Column("out_time", sa.String(5)),
        sa.Column("total_working_hrs", sa.String(16)),
        sa.Column("reporting_manager_code", sa.String(50)),
        sa.Column("reporting_manager_name", sa.String(200)),
        sa.Column("apply_type", sa.String(80)),
        sa.Column("apply_date", sa.Date()),
        sa.Column("apply_status", sa.String(30)),
        sa.Column("accepted_date", sa.Date()),
        sa.Column("accepted_manager_code", sa.String(50)),
        sa.Column("accepted_manager_name", sa.String(200)),
        sa.Column("total_working_days", sa.String(16)),
        sa.Column("is_matched", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("employee_code", "attendance_date", name="uq_pocket_day_status_code_date"),
        schema=schema,
    )
    op.create_index("ix_pocket_day_status_date", "pocket_day_status", ["attendance_date"], schema=schema)
    op.create_index("ix_pocket_day_status_rm", "pocket_day_status", ["reporting_manager_code"], schema=schema)
    op.create_table(
        "pocket_holiday",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("location", sa.String(200), nullable=False),
        sa.Column("holiday_date", sa.Date(), nullable=False),
        sa.Column("name", sa.String(200)),
        sa.Column("is_optional", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("missing_since", sa.Date()),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("location", "holiday_date", name="uq_pocket_holiday_loc_date"),
        schema=schema,
    )
    op.create_index("ix_pocket_holiday_year", "pocket_holiday", ["year"], schema=schema)


def downgrade() -> None:
    schema = _s()
    op.drop_index("ix_pocket_holiday_year", table_name="pocket_holiday", schema=schema)
    op.drop_table("pocket_holiday", schema=schema)
    op.drop_index("ix_pocket_day_status_rm", table_name="pocket_day_status", schema=schema)
    op.drop_index("ix_pocket_day_status_date", table_name="pocket_day_status", schema=schema)
    op.drop_table("pocket_day_status", schema=schema)
