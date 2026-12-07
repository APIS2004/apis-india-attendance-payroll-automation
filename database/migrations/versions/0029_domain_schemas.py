"""Domain schemas (docs/architecture/DATABASE_BLUEPRINT.md, section 6 and Phase 1).

Moves every table out of the first schemas (`daily`, and the unused `staging` / `reporting`) into its domain schema:
ref, hr, attendance, payroll, sales, comms, audit, security, ops. Table names, columns, keys and data do not change.

PostgreSQL only: `ALTER TABLE ... SET SCHEMA` (indexes, constraints and owned sequences move with the table). On SQLite
every schema is flattened into one namespace, so there is nothing to do.

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-07
"""
from __future__ import annotations

from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None

DOMAIN_SCHEMAS = ("ref", "hr", "attendance", "payroll", "sales", "comms", "audit", "security", "ops")

# table -> (schema created by 0001-0028, domain schema). Kept here (not imported from the models) so this revision
# never changes when the models do; tests/integration/test_postgres.py checks it against the models.
MOVES: dict[str, tuple[str, str]] = {
    "day_upload": ("daily", "attendance"),
    "employee_day": ("daily", "attendance"),
    "monthly_summary": ("daily", "attendance"),
    "permission_entry": ("daily", "attendance"),
    "permission_day_status": ("daily", "attendance"),
    "pocket_attendance": ("daily", "attendance"),
    "pocket_day_status": ("daily", "attendance"),
    "app_setting": ("daily", "ref"),
    "pocket_holiday": ("daily", "ref"),
    "pocket_lookup": ("daily", "ref"),
    "employee": ("daily", "hr"),
    "employee_change": ("daily", "hr"),
    "pocket_employee": ("daily", "hr"),
    "pocket_change": ("daily", "hr"),
    "pocket_reporting_line": ("daily", "hr"),
    "email_log": ("daily", "comms"),
    "mail_recipient": ("daily", "comms"),
    "mail_item": ("daily", "comms"),
    "sales_mail_item": ("daily", "comms"),
    "job_run": ("daily", "ops"),
    "pocket_sync_run": ("daily", "ops"),
    "sales_job_run": ("daily", "ops"),
    "pocket_salary": ("daily", "payroll"),
    "payroll_employee": ("daily", "payroll"),
    "payroll_employee_change": ("daily", "payroll"),
    "payroll_run": ("daily", "payroll"),
    "payroll_line": ("daily", "payroll"),
    "payroll_event": ("daily", "payroll"),
    "payslip_dispatch": ("daily", "payroll"),
    "sales_employee": ("daily", "sales"),
    "sales_day_upload": ("daily", "sales"),
    "sales_employee_day": ("daily", "sales"),
    "sales_location": ("daily", "sales"),
    "sales_device": ("daily", "sales"),
    "sales_call": ("daily", "sales"),
    "sales_outlet": ("daily", "sales"),
    "sales_case": ("daily", "sales"),
    "sales_history_day": ("daily", "sales"),
    "sales_photo": ("daily", "sales"),
    "sales_day_score": ("daily", "sales"),
    "sales_photo_pair": ("daily", "sales"),
}


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for schema in DOMAIN_SCHEMAS:
        op.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
    for table, (old, new) in MOVES.items():
        op.execute(f'ALTER TABLE "{old}"."{table}" SET SCHEMA "{new}"')


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    for table, (old, new) in MOVES.items():
        op.execute(f'ALTER TABLE "{new}"."{table}" SET SCHEMA "{old}"')
