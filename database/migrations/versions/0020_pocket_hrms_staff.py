"""Add Pocket HRMS Staff & Employee Management tables (pocket_employee, pocket_attendance, pocket_sync_run).

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-28
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def _s() -> str | None:
    return None if op.get_bind().dialect.name == "sqlite" else "daily"


def upgrade() -> None:
    schema = _s()
    op.create_table(
        "pocket_employee",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("code", sa.String(50), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("first_name", sa.String(150)),
        sa.Column("middle_name", sa.String(100)),
        sa.Column("last_name", sa.String(100)),
        sa.Column("company", sa.String(150)),
        sa.Column("category", sa.String(100)),
        sa.Column("department", sa.String(150)),
        sa.Column("designation", sa.String(150)),
        sa.Column("grade", sa.String(80)),
        sa.Column("branch", sa.String(100)),
        sa.Column("location", sa.String(200)),
        sa.Column("city", sa.String(100)),
        sa.Column("state", sa.String(100)),
        sa.Column("cost_centre", sa.String(150)),
        sa.Column("hod_name", sa.String(200)),
        sa.Column("emp_status", sa.String(40), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("date_of_joining", sa.Date()),
        sa.Column("confirmation_date", sa.Date()),
        sa.Column("resignation_date", sa.Date()),
        sa.Column("last_working_date", sa.Date()),
        sa.Column("work_email", sa.String(320)),
        sa.Column("raw_hash", sa.String(64), nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        schema=schema,
    )
    op.create_index("ix_pocket_employee_status", "pocket_employee", ["emp_status"], schema=schema)
    op.create_index("ix_pocket_employee_dept", "pocket_employee", ["department"], schema=schema)
    op.create_index("ix_pocket_employee_loc", "pocket_employee", ["location"], schema=schema)
    op.create_index("ix_pocket_employee_hod", "pocket_employee", ["hod_name"], schema=schema)

    op.create_table(
        "pocket_attendance",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True, autoincrement=True),
        sa.Column("employee_code", sa.String(50), nullable=False),
        sa.Column("employee_name", sa.String(200)),
        sa.Column("designation", sa.String(150)),
        sa.Column("grade", sa.String(80)),
        sa.Column("attendance_date", sa.Date(), nullable=False),
        sa.Column("in_time", sa.String(16)),
        sa.Column("out_time", sa.String(16)),
        sa.Column("in_raw", sa.String(32)),
        sa.Column("out_raw", sa.String(32)),
        sa.Column("early_time", sa.String(16)),
        sa.Column("late_time", sa.String(16)),
        sa.Column("total_working_hrs", sa.String(16)),
        sa.Column("ot_hours", sa.String(16)),
        sa.Column("normal_working_hours", sa.String(16)),
        sa.Column("normal_working_hours_woho", sa.String(16)),
        sa.Column("punch_state", sa.String(32), nullable=False),
        sa.Column("is_matched", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("employee_code", "attendance_date", name="uq_pocket_att_code_date"),
        schema=schema,
    )
    op.create_index("ix_pocket_att_date", "pocket_attendance", ["attendance_date"], schema=schema)
    op.create_index("ix_pocket_att_code", "pocket_attendance", ["employee_code"], schema=schema)

    op.create_table(
        "pocket_sync_run",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True, autoincrement=True),
        sa.Column("sync_type", sa.String(30), nullable=False),
        sa.Column("target_from", sa.Date()),
        sa.Column("target_to", sa.Date()),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("records_fetched", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("records_inserted", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("records_updated", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("records_unchanged", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duplicates_skipped", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("partial_skipped", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unmatched_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_kind", sa.String(40)),
        sa.Column("error_message", sa.String(500)),
        sa.Column("triggered_by", sa.String(100), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        schema=schema,
    )
    op.create_index("ix_pocket_sync_started", "pocket_sync_run", ["started_at"], schema=schema)


def downgrade() -> None:
    schema = _s()
    op.drop_index("ix_pocket_sync_started", table_name="pocket_sync_run", schema=schema)
    op.drop_table("pocket_sync_run", schema=schema)
    op.drop_index("ix_pocket_att_code", table_name="pocket_attendance", schema=schema)
    op.drop_index("ix_pocket_att_date", table_name="pocket_attendance", schema=schema)
    op.drop_table("pocket_attendance", schema=schema)
    op.drop_index("ix_pocket_employee_hod", table_name="pocket_employee", schema=schema)
    op.drop_index("ix_pocket_employee_loc", table_name="pocket_employee", schema=schema)
    op.drop_index("ix_pocket_employee_dept", table_name="pocket_employee", schema=schema)
    op.drop_index("ix_pocket_employee_status", table_name="pocket_employee", schema=schema)
    op.drop_table("pocket_employee", schema=schema)
