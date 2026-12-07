"""Exact answer cache for single data questions (blueprint 10.3). The key is the normalised question, the user's
permissions and the current data versions: when any data the answer could come from changes, the key changes, so a
cached answer is never stale. Entries also expire after ai.answer_cache_minutes. The question itself is not stored
(only its hash inside the key); the answer text is, until it expires.
"""

from __future__ import annotations

import hashlib
import re
from datetime import timedelta

from sqlalchemy import delete
from sqlalchemy.orm import Session

from core.timeutils import now_utc, today_ist
from database.models.ai import AnswerCache
from dataplatform.versions import current

DOMAINS = ("hr", "attendance", "payroll", "sales", "ref", "ingest", "comms")


def normalise(question: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s%./-]", " ", question.lower())).strip()


def key_for(session: Session, question: str, permissions: frozenset[str], route: str) -> str:
    raw = "|".join((route, normalise(question), ",".join(sorted(permissions)), current(session, DOMAINS),
                    today_ist().isoformat()))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get(session: Session, key: str) -> dict | None:
    row = session.get(AnswerCache, key)
    if row is None:
        return None
    expires = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=now_utc().tzinfo)
    if expires <= now_utc():
        return None
    row.hits += 1
    return row.payload


def put(session: Session, key: str, route: str, payload: dict, minutes: int) -> None:
    if minutes <= 0:
        return
    ts = now_utc()
    try:
        with session.begin_nested():
            session.execute(delete(AnswerCache).where(AnswerCache.expires_at <= ts))
            row = session.get(AnswerCache, key)
            if row is None:
                session.add(AnswerCache(key=key, route=route, payload=payload, created_at=ts,
                                        expires_at=ts + timedelta(minutes=minutes)))
            else:
                row.payload, row.expires_at = payload, ts + timedelta(minutes=minutes)
    except Exception:                   # noqa: BLE001 - the cache never fails an answer
        pass
