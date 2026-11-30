"""Module 4 payroll: salary master, payroll runs and lines, approval trail, payslip delivery.

Additive only: six new tables. No existing data is changed.

Revision ID: 0028
Revises: 0027
Create Date: 2026-11-30
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

BigId = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
TS = sa.DateTime(timezone=True)


def Money() -> sa.Numeric:
    return sa.Numeric(14, 2)


def _s() -> str | None:
    return None if op.get_bind().dialect.name == "sqlite" else "daily"


def _money(*names: str) -> list[sa.Column]:
    return [sa.Column(n, Money(), nullable=False, server_default="0") for n in names]


def upgrade() -> None:
    schema = _s()
    op.create_table(
        "payroll_employee",
        sa.Column("code", sa.String(50), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("department", sa.String(150)),
        sa.Column("designation", sa.String(150)),
        sa.Column("category", sa.String(100)),
        sa.Column("cadre", sa.String(10)),
        sa.Column("grade", sa.String(20)),
        sa.Column("gender", sa.String(20)),
        sa.Column("location", sa.String(100)),
        sa.Column("date_of_joining", sa.Date()),
        sa.Column("date_of_leaving", sa.Date()),
        sa.Column("email", sa.String(320)),
        sa.Column("bank_name", sa.String(100)),
        sa.Column("bank_account", sa.String(40)),
        sa.Column("ifsc", sa.String(20)),
        sa.Column("pan", sa.String(20)),
        sa.Column("uan", sa.String(20)),
        sa.Column("pf_number", sa.String(40)),
        sa.Column("esi_number", sa.String(30)),
        *_money("min_wages", "ctc", "employer_nps", "employer_pf_ctc", "employer_esic_ctc", "mediclaim", "gift", "lta"),
        sa.Column("basic", Money()),
        sa.Column("cea", Money()),
        sa.Column("variable_percent", sa.Numeric(7, 4)),
        sa.Column("reimbursements", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("pf_applicable", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("pf_on_full_basic", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("vpf_percent", sa.Numeric(6, 2), nullable=False, server_default="12"),
        sa.Column("nps_percent", sa.Numeric(6, 2), nullable=False, server_default="0"),
        sa.Column("nps_amount", Money()),
        sa.Column("esic_flag", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("mediclaim_opt_out", sa.Boolean(), nullable=False, server_default=sa.false()),
        *_money("monthly_tds"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("source", sa.String(20), nullable=False, server_default="MANUAL"),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.Column("updated_by", sa.String(100)),
        schema=schema,
    )
    op.create_table(
        "payroll_employee_change",
        sa.Column("id", BigId, primary_key=True, autoincrement=True),
        sa.Column("employee_code", sa.String(50), nullable=False),
        sa.Column("action", sa.String(12), nullable=False),
        sa.Column("changes", sa.Text(), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("actor", sa.String(100), nullable=False),
        sa.Column("occurred_at", TS, nullable=False),
        schema=schema,
    )
    op.create_index("ix_payroll_employee_change_code", "payroll_employee_change", ["employee_code"], schema=schema)
    op.create_table(
        "payroll_run",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("month", sa.String(7), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="DRAFT"),
        sa.Column("policy_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("policy_approved", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("policy_snapshot", sa.Text(), nullable=False),
        sa.Column("attendance_to", sa.Date()),
        sa.Column("totals", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("notes", sa.String(1000)),
        sa.Column("created_by", sa.String(100), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("calculated_at", TS),
        sa.Column("submitted_by", sa.String(100)),
        sa.Column("submitted_at", TS),
        sa.Column("approved_by", sa.String(100)),
        sa.Column("approved_at", TS),
        sa.Column("locked_by", sa.String(100)),
        sa.Column("locked_at", TS),
        sa.Column("updated_at", TS, nullable=False),
        sa.UniqueConstraint("month", name="uq_payroll_run_month"),
        schema=schema,
    )
    run_fk = "payroll_run.id" if schema is None else f"{schema}.payroll_run.id"
    op.create_table(
        "payroll_line",
        sa.Column("id", BigId, primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey(run_fk, name="fk_payroll_line_run_id_payroll_run"), nullable=False),
        sa.Column("employee_code", sa.String(50), nullable=False),
        sa.Column("employee_name", sa.String(200), nullable=False),
        sa.Column("department", sa.String(150)),
        sa.Column("total_days", sa.Integer(), nullable=False),
        sa.Column("paid_days", sa.Numeric(6, 2), nullable=False),
        sa.Column("lop_days", sa.Numeric(6, 2), nullable=False, server_default="0"),
        sa.Column("attendance", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("inputs", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("master", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("result", sa.Text(), nullable=False, server_default="{}"),
        *_money("gross_earned", "reimbursement_earned", "total_deductions", "net_pay", "ctc_earned"),
        sa.Column("exceptions", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("updated_by", sa.String(100)),
        sa.Column("updated_at", TS, nullable=False),
        sa.UniqueConstraint("run_id", "employee_code", name="uq_payroll_line_run_code"),
        schema=schema,
    )
    op.create_index("ix_payroll_line_run", "payroll_line", ["run_id"], schema=schema)
    op.create_table(
        "payroll_event",
        sa.Column("id", BigId, primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(30), nullable=False),
        sa.Column("actor", sa.String(100), nullable=False),
        sa.Column("comment", sa.String(1000)),
        sa.Column("detail", sa.Text()),
        sa.Column("occurred_at", TS, nullable=False),
        schema=schema,
    )
    op.create_index("ix_payroll_event_run", "payroll_event", ["run_id"], schema=schema)
    op.create_table(
        "payslip_dispatch",
        sa.Column("id", BigId, primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("employee_code", sa.String(50), nullable=False),
        sa.Column("email", sa.String(320)),
        sa.Column("status", sa.String(10), nullable=False, server_default="PENDING"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(500)),
        sa.Column("pdf_sha256", sa.String(64)),
        sa.Column("outbox_file", sa.String(500)),
        sa.Column("sent_by", sa.String(100)),
        sa.Column("sent_at", TS),
        sa.Column("updated_at", TS, nullable=False),
        sa.UniqueConstraint("run_id", "employee_code", name="uq_payslip_dispatch_run_code"),
        schema=schema,
    )
    op.create_index("ix_payslip_dispatch_run", "payslip_dispatch", ["run_id"], schema=schema)


def downgrade() -> None:
    schema = _s()
    op.drop_index("ix_payslip_dispatch_run", table_name="payslip_dispatch", schema=schema)
    op.drop_table("payslip_dispatch", schema=schema)
    op.drop_index("ix_payroll_event_run", table_name="payroll_event", schema=schema)
    op.drop_table("payroll_event", schema=schema)
    op.drop_index("ix_payroll_line_run", table_name="payroll_line", schema=schema)
    op.drop_table("payroll_line", schema=schema)
    op.drop_table("payroll_run", schema=schema)
    op.drop_index("ix_payroll_employee_change_code", table_name="payroll_employee_change", schema=schema)
    op.drop_table("payroll_employee_change", schema=schema)
    op.drop_table("payroll_employee", schema=schema)
