"""Full punch timestamps and optimistic locking.

- attendance.pocket_attendance: `in_at`, `out_at` (UTC timestamps). Blueprint 6.1: punches are full timestamps because
  night shifts cross midnight; an out time before the in time is the next day. Existing rows are filled from
  attendance_date + in_time / out_time (IST). in_time / out_time stay as received.
- hr.employee: `row_version` for If-Match on the v2 API (starts at 1 for every row).

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-07
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)
IST = ZoneInfo("Asia/Kolkata")


def _s(name: str) -> str | None:
    return None if op.get_bind().dialect.name == "sqlite" else name


def _at(day, hhmm):
    try:
        hh, mm = (int(x) for x in (hhmm or "").split(":")[:2])
        return datetime.combine(day, time(hh, mm), tzinfo=IST)
    except (ValueError, TypeError):
        return None


def upgrade() -> None:
    att = _s("attendance")
    with op.batch_alter_table("pocket_attendance", schema=att) as b:
        b.add_column(sa.Column("in_at", TS))
        b.add_column(sa.Column("out_at", TS))
    with op.batch_alter_table("employee", schema=_s("hr")) as b:
        b.add_column(sa.Column("row_version", sa.Integer(), nullable=False, server_default="1"))

    bind = op.get_bind()
    sqlite = bind.dialect.name == "sqlite"
    t = sa.table("pocket_attendance", sa.column("id"), sa.column("attendance_date", sa.Date()), sa.column("in_time"),
                 sa.column("out_time"), sa.column("in_at", TS), sa.column("out_at", TS), schema=att)
    rows = bind.execute(sa.select(t.c.id, t.c.attendance_date, t.c.in_time, t.c.out_time)
                        .where(sa.or_(t.c.in_time.is_not(None), t.c.out_time.is_not(None)))).all()
    updates = []
    for rid, day, tin, tout in rows:
        start, end = _at(day, tin), _at(day, tout)
        if start and end and end < start:
            end += timedelta(days=1)
        conv = (lambda d: d.astimezone(timezone.utc).replace(tzinfo=None)) if sqlite else (lambda d: d.astimezone(timezone.utc))
        updates.append({"rid": rid, "a": conv(start) if start else None, "b": conv(end) if end else None})
    if updates:
        bind.execute(t.update().where(t.c.id == sa.bindparam("rid")).values(in_at=sa.bindparam("a"), out_at=sa.bindparam("b")),
                     updates)


def downgrade() -> None:
    with op.batch_alter_table("employee", schema=_s("hr")) as b:
        b.drop_column("row_version")
    with op.batch_alter_table("pocket_attendance", schema=_s("attendance")) as b:
        b.drop_column("out_at")
        b.drop_column("in_at")
