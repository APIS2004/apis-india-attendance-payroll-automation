"""ops.outbox: events written in the same transaction as the change, processed later by a worker (blueprint 7, 11).

    publish(session, "embed", {...})          inside the caller's transaction: rolled back with it
    claim(session, "embed", limit)             FOR UPDATE SKIP LOCKED on PostgreSQL (several workers never take the
                                               same row); on SQLite one process at a time holds the write lock anyway
    done(row) / failed(row, error)             failed rows retry with a growing delay, up to MAX_ATTEMPTS
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.timeutils import now_utc
from database.models.platform import Outbox

MAX_ATTEMPTS = 6


def publish(session: Session, topic: str, payload: dict | None = None) -> Outbox:
    row = Outbox(topic=topic, payload=payload)
    session.add(row)
    return row


def claim(session: Session, topic: str, limit: int = 50) -> list[Outbox]:
    q = (select(Outbox).where(Outbox.topic == topic, Outbox.done_at.is_(None), Outbox.available_at <= now_utc(),
                              Outbox.attempts < MAX_ATTEMPTS)
         .order_by(Outbox.id).limit(limit))
    if session.get_bind().dialect.name == "postgresql":
        q = q.with_for_update(skip_locked=True)
    return list(session.scalars(q))


def done(row: Outbox) -> None:
    row.done_at, row.error = now_utc(), None


def failed(row: Outbox, error: str) -> None:
    row.attempts += 1
    row.error = error[:500]
    row.available_at = now_utc() + timedelta(minutes=2 ** min(row.attempts, 8))


def pending(session: Session, topic: str | None = None) -> int:
    from sqlalchemy import func
    q = select(func.count()).select_from(Outbox).where(Outbox.done_at.is_(None), Outbox.attempts < MAX_ATTEMPTS)
    if topic:
        q = q.where(Outbox.topic == topic)
    return session.scalar(q) or 0
