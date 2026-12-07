"""PostgreSQL only (nothing on SQLite): full-text search on APISIQ passages, and the read-only role APISIQ's data
queries run as.

- ai.ai_chunk.tsv: a generated tsvector (heading + text, 'simple' configuration: names and codes are not stemmed),
  GIN-indexed. Search: ai/search.py.
- apis_readonly (created by the install script; skipped here if absent or not ours to grant): USAGE on the domain
  schemas, column-level SELECT on the tables APISIQ may read, never the protected columns (bank account, PAN, password
  hash, ...). Row-level security on the payroll and access tables admits apis_readonly only when the request's
  permissions (set_config('app.permissions')) include the right one. The owner (apis_app) is not subject to RLS, so the
  application is unaffected.
- pgvector is optional: the install script enables it where Windows allows the library; search checks pg_extension.

The table lists are frozen here (copied from ai/dataquery.py at 0033); later tables need their own migration.

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-07
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None

ROLE = "apis_readonly"
SCHEMAS = ("ref", "hr", "attendance", "payroll", "sales", "comms", "audit", "security", "ops", "ingest", "ai")
ANY_USER = (
    "day_upload", "employee_day", "employee", "employee_change", "email_log", "mail_item", "mail_recipient",
    "job_run", "monthly_summary", "permission_entry", "permission_day_status",
    "pocket_employee", "pocket_attendance", "pocket_day_status", "pocket_holiday", "pocket_reporting_line",
    "pocket_lookup", "pocket_change", "pocket_sync_run",
    "sales_employee", "sales_employee_day", "sales_day_upload", "sales_mail_item", "sales_case", "sales_day_score",
    "sales_history_day", "sales_job_run", "sales_call", "sales_outlet", "sales_device", "sales_photo",
    "sales_photo_pair", "sales_location")
BY_PERMISSION = {
    "VIEW_PAYROLL": ("pocket_salary", "payroll_employee", "payroll_employee_change", "payroll_run", "payroll_line",
                     "payroll_event", "payslip_dispatch"),
    "ADMIN_USERS": ("user_activity_log", "app_user", "user_role", "app_role", "role_permission", "permission",
                    "page_view_daily"),
    "MANAGE_SETTINGS": ("app_setting",),
}
DENY_COLUMNS = ("password_hash", "session_version", "bank_account", "ifsc", "pan", "uan", "pf_number", "esi_number",
                "content", "raw_hash", "sha256", "pdf_sha256", "phash")
POLICY = "apisiq_permission"


def _pg() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _role_ready(conn) -> bool:
    """The role exists and this login may grant to it (owner of the tables: yes; membership is not needed)."""
    return conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": ROLE}).first() is not None


def _columns(conn, table: str) -> tuple[str, list[str]] | None:
    rows = conn.execute(text(
        "SELECT table_schema, column_name FROM information_schema.columns "
        "WHERE table_name = :t AND table_schema = ANY(:s) ORDER BY ordinal_position"),
        {"t": table, "s": list(SCHEMAS)}).all()
    if not rows:
        return None
    return rows[0][0], [c for _, c in rows if c not in DENY_COLUMNS]


def upgrade() -> None:
    if not _pg():
        return
    op.execute("ALTER TABLE ai.ai_chunk ADD COLUMN IF NOT EXISTS tsv tsvector GENERATED ALWAYS AS "
               "(to_tsvector('simple', coalesce(heading, '') || ' ' || text)) STORED")
    op.execute("CREATE INDEX IF NOT EXISTS ix_ai_chunk_tsv ON ai.ai_chunk USING gin (tsv)")

    conn = op.get_bind()
    if not _role_ready(conn):
        return
    for s in SCHEMAS:
        op.execute(f'GRANT USAGE ON SCHEMA "{s}" TO {ROLE}')
    for table in ANY_USER + tuple(t for ts in BY_PERMISSION.values() for t in ts):
        found = _columns(conn, table)
        if found is None:
            continue
        schema, cols = found
        op.execute(f'REVOKE ALL ON "{schema}"."{table}" FROM {ROLE}')
        op.execute(f'GRANT SELECT ({", ".join(chr(34) + c + chr(34) for c in cols)}) ON "{schema}"."{table}" TO {ROLE}')
    for perm, tables in BY_PERMISSION.items():
        for table in tables:
            found = _columns(conn, table)
            if found is None:
                continue
            schema = found[0]
            op.execute(f'ALTER TABLE "{schema}"."{table}" ENABLE ROW LEVEL SECURITY')
            op.execute(f'DROP POLICY IF EXISTS {POLICY} ON "{schema}"."{table}"')
            op.execute(f'CREATE POLICY {POLICY} ON "{schema}"."{table}" FOR SELECT TO {ROLE} USING '
                       f"('{perm}' = ANY (string_to_array(coalesce(current_setting('app.permissions', true), ''), ',')))")


def downgrade() -> None:
    if not _pg():
        return
    conn = op.get_bind()
    if _role_ready(conn):
        for perm, tables in BY_PERMISSION.items():
            for table in tables:
                found = _columns(conn, table)
                if found is not None:
                    op.execute(f'DROP POLICY IF EXISTS {POLICY} ON "{found[0]}"."{table}"')
                    op.execute(f'ALTER TABLE "{found[0]}"."{table}" DISABLE ROW LEVEL SECURITY')
        for table in ANY_USER + tuple(t for ts in BY_PERMISSION.values() for t in ts):
            found = _columns(conn, table)
            if found is not None:
                op.execute(f'REVOKE ALL ON "{found[0]}"."{table}" FROM {ROLE}')
        for s in SCHEMAS:
            op.execute(f'REVOKE USAGE ON SCHEMA "{s}" FROM {ROLE}')
    op.execute("DROP INDEX IF EXISTS ai.ix_ai_chunk_tsv")
    op.execute("ALTER TABLE ai.ai_chunk DROP COLUMN IF EXISTS tsv")
