"""Widen two Module 1 routing-master columns that hold longer values than declared.

Found by `main.py db-profile` on the production database (read-only, 2026-12-07): `employee.source` holds a 12-character
value in a 10-character column (1 row) and `employee_change.action` a 27-character value in a 20-character column
(556 rows). SQLite does not enforce declared lengths; PostgreSQL does and would reject those rows. Widening keeps every
value as it is (no data is cut or dropped).

SQLite: nothing to do (lengths are not enforced; the models carry the new lengths). PostgreSQL: ALTER COLUMN TYPE.

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-07
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

CHANGES = (("employee", "source", 10, 20), ("employee_change", "action", 20, 40))


def upgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        return
    for table, column, old, new in CHANGES:
        op.alter_column(table, column, type_=sa.String(new), existing_type=sa.String(old), schema="hr")


def downgrade() -> None:
    if op.get_bind().dialect.name == "sqlite":
        return
    for table, column, old, new in CHANGES:
        op.alter_column(table, column, type_=sa.String(old), existing_type=sa.String(new), schema="hr")
