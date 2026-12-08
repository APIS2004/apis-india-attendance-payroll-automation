"""PostgreSQL only (nothing on SQLite): APISIQ reads every module.

The read-only role apis_readonly (migration 0033) gets column-level SELECT on the tables APISIQ newly reads (data loads
and quality, freshness, company; department access and API timings for administrators), and loses the columns newly
protected in ai/catalog.py (server file paths, file hashes, selfie links). Row-level security on the two new
administrator tables, as in 0033. Skipped when the role is absent or not ours to grant.

The lists are frozen here (copied from ai/catalog.py at 0034); later tables need their own migration.

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-08
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None

ROLE = "apis_readonly"
SCHEMAS = ("ref", "hr", "attendance", "payroll", "sales", "comms", "audit", "security", "ops", "ingest", "ai")
NEW_ANY_USER = ("ingest_source", "ingest_batch", "dq_rule", "dq_issue", "data_version", "company")
NEW_ADMIN = ("user_department_access", "latency_daily")
NEWLY_DENIED = ("stored_path", "bizom_path", "permission_path", "onduty_path", "bizom_sha256", "permission_sha256",
                "onduty_sha256", "archive_path", "archive_sha256", "outbox_file", "file_sha256", "photo_url", "url")
DENY_COLUMNS = ("password_hash", "session_version", "bank_account", "ifsc", "pan", "uan", "pf_number", "esi_number",
                "content", "raw_hash", "sha256", "pdf_sha256", "phash") + NEWLY_DENIED
# tables granted in 0033 that hold a newly denied column
REGRANT = ("day_upload", "monthly_summary", "mail_item", "email_log", "sales_mail_item", "sales_employee_day",
           "sales_photo", "payslip_dispatch")
POLICY = "apisiq_permission"


def _pg() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _role_ready(conn) -> bool:
    return conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": ROLE}).first() is not None


def _columns(conn, table: str, deny: tuple[str, ...]) -> tuple[str, list[str]] | None:
    rows = conn.execute(text(
        "SELECT table_schema, column_name FROM information_schema.columns "
        "WHERE table_name = :t AND table_schema = ANY(:s) ORDER BY ordinal_position"),
        {"t": table, "s": list(SCHEMAS)}).all()
    if not rows:
        return None
    return rows[0][0], [c for _, c in rows if c not in deny]


def _grant(conn, table: str, deny: tuple[str, ...]) -> str | None:
    found = _columns(conn, table, deny)
    if found is None:
        return None
    schema, cols = found
    op.execute(f'REVOKE ALL ON "{schema}"."{table}" FROM {ROLE}')
    op.execute(f'GRANT SELECT ({", ".join(chr(34) + c + chr(34) for c in cols)}) ON "{schema}"."{table}" TO {ROLE}')
    return schema


def upgrade() -> None:
    if not _pg():
        return
    conn = op.get_bind()
    if not _role_ready(conn):
        return
    for table in NEW_ANY_USER + NEW_ADMIN + REGRANT:
        _grant(conn, table, DENY_COLUMNS)
    for table in NEW_ADMIN:
        found = _columns(conn, table, DENY_COLUMNS)
        if found is None:
            continue
        schema = found[0]
        op.execute(f'ALTER TABLE "{schema}"."{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'DROP POLICY IF EXISTS {POLICY} ON "{schema}"."{table}"')
        op.execute(f'CREATE POLICY {POLICY} ON "{schema}"."{table}" FOR SELECT TO {ROLE} USING '
                   "('ADMIN_USERS' = ANY (string_to_array(coalesce(current_setting('app.permissions', true), ''), ',')))")


def downgrade() -> None:
    if not _pg():
        return
    conn = op.get_bind()
    if not _role_ready(conn):
        return
    for table in NEW_ADMIN:
        found = _columns(conn, table, ())
        if found is not None:
            op.execute(f'DROP POLICY IF EXISTS {POLICY} ON "{found[0]}"."{table}"')
            op.execute(f'ALTER TABLE "{found[0]}"."{table}" DISABLE ROW LEVEL SECURITY')
    for table in NEW_ANY_USER + NEW_ADMIN:
        found = _columns(conn, table, ())
        if found is not None:
            op.execute(f'REVOKE ALL ON "{found[0]}"."{table}" FROM {ROLE}')
    old_deny = DENY_COLUMNS[:-len(NEWLY_DENIED)]
    for table in REGRANT:
        _grant(conn, table, old_deny)
