"""Phase P12: Pocket HRMS reporting lines, official lookup lists and latest salary (Module 4 groundwork).

Additive only: three new tables. No existing data is changed.

Revision ID: 0024
Revises: 0023
Create Date: 2026-11-29
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def _s() -> str | None:
    return None if op.get_bind().dialect.name == "sqlite" else "daily"


def upgrade() -> None:
    schema = _s()
    op.create_table(
        "pocket_reporting_line",
        sa.Column("employee_code", sa.String(50), primary_key=True),
        sa.Column("manager_raw", sa.String(200)),
        sa.Column("manager_code", sa.String(50)),
        sa.Column("manager_name", sa.String(200)),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        schema=schema,
    )
    op.create_table(
        "pocket_lookup",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("field", sa.String(60), nullable=False),
        sa.Column("item_id", sa.String(40)),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("missing_since", sa.Date()),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("field", "name", name="uq_pocket_lookup_field_name"),
        schema=schema,
    )
    op.create_table(
        "pocket_salary",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), primary_key=True, autoincrement=True),
        sa.Column("employee_code", sa.String(50), nullable=False),
        sa.Column("fetch_month", sa.String(7), nullable=False),
        sa.Column("net_pay", sa.Numeric(14, 2)),
        sa.Column("gross", sa.Numeric(14, 2)),
        sa.Column("total_deductions", sa.Numeric(14, 2)),
        sa.Column("has_payroll", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fetched_by", sa.String(100), nullable=False),
        sa.UniqueConstraint("employee_code", "fetch_month", name="uq_pocket_salary_code_month"),
        schema=schema,
    )
    op.create_index("ix_pocket_salary_month", "pocket_salary", ["fetch_month"], schema=schema)


def downgrade() -> None:
    schema = _s()
    op.drop_index("ix_pocket_salary_month", table_name="pocket_salary", schema=schema)
    op.drop_table("pocket_salary", schema=schema)
    op.drop_table("pocket_lookup", schema=schema)
    op.drop_table("pocket_reporting_line", schema=schema)
