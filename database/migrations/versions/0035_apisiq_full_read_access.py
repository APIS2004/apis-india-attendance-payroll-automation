"""PostgreSQL only (nothing on SQLite): APISIQ reads every table and every column (decided 08-Dec-2026).

The read-only role apis_readonly (0033) gets SELECT on every table in the domain schemas, all columns, and on tables
created later (default privileges for the role that runs migrations). The row-level security policies 0033 / 0034
put on payroll and administration tables for this role are removed, so every APISIQ user (Admin and HR) reads all
rows. The role still has no INSERT / UPDATE / DELETE, and the query still runs in a READ ONLY transaction.

Skipped when the role is absent or not ours to grant. Downgrade restores the 0033 + 0034 grants and policies.

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-08
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic import op
from sqlalchemy import text

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None

ROLE = "apis_readonly"
SCHEMAS = ("ref", "hr", "attendance", "payroll", "sales", "comms", "audit", "security", "ops", "ingest", "ai")
POLICY = "apisiq_permission"


def _pg() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def _role_ready(conn) -> bool:
    return conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": ROLE}).first() is not None


def _tables(conn) -> list[tuple[str, str]]:
    return [tuple(r) for r in conn.execute(text(
        "SELECT schemaname, tablename FROM pg_tables WHERE schemaname = ANY(:s) ORDER BY 1, 2"),
        {"s": list(SCHEMAS)}).all()]


def _policies(conn) -> list[tuple[str, str]]:
    return [tuple(r) for r in conn.execute(text(
        "SELECT schemaname, tablename FROM pg_policies WHERE policyname = :p AND schemaname = ANY(:s)"),
        {"p": POLICY, "s": list(SCHEMAS)}).all()]


def upgrade() -> None:
    if not _pg():
        return
    conn = op.get_bind()
    if not _role_ready(conn):
        return
    for s in SCHEMAS:
        op.execute(f'GRANT USAGE ON SCHEMA "{s}" TO {ROLE}')
        op.execute(f'ALTER DEFAULT PRIVILEGES IN SCHEMA "{s}" GRANT SELECT ON TABLES TO {ROLE}')
    for schema, table in _tables(conn):
        op.execute(f'REVOKE ALL ON "{schema}"."{table}" FROM {ROLE}')
        op.execute(f'GRANT SELECT ON "{schema}"."{table}" TO {ROLE}')
    for schema, table in _policies(conn):
        op.execute(f'DROP POLICY IF EXISTS {POLICY} ON "{schema}"."{table}"')
        op.execute(f'ALTER TABLE "{schema}"."{table}" DISABLE ROW LEVEL SECURITY')


def _run_upgrade(name: str) -> None:
    path = Path(__file__).with_name(name)
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load migration {name}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.upgrade()


def downgrade() -> None:
    if not _pg():
        return
    conn = op.get_bind()
    if not _role_ready(conn):
        return
    for s in SCHEMAS:
        op.execute(f'ALTER DEFAULT PRIVILEGES IN SCHEMA "{s}" REVOKE SELECT ON TABLES FROM {ROLE}')  # nosec B608 - fixed schema and role names, no input
    for schema, table in _tables(conn):
        op.execute(f'REVOKE ALL ON "{schema}"."{table}" FROM {ROLE}')
    _run_upgrade("0033_postgres_search_and_readonly.py")      # column grants and policies as they were
    _run_upgrade("0034_apisiq_all_modules_grants.py")
