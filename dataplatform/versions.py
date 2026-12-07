"""Data versions and the versioned cache (blueprint 11 and 13).

Every committed change bumps a counter per data domain (ops.data_version). A cached value is stored with the versions it
was computed at; a read compares them with the current ones, so a value computed before a change is never served.

    cached(session, key, domains, compute)  ->  value, "hit" | "stored" | "computed"

Two levels: an in-process dict (fastest; one per web process) and ops.agg_cache (shared by every process and kept
across restarts). Values must be JSON-serialisable.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.timeutils import now_utc
from database.models.platform import AggCache, DataVersion

_LOCAL_MAX = 256
_local: OrderedDict[str, tuple[str, object]] = OrderedDict()
_lock = threading.Lock()


def bump(session: Session, *domains: str) -> None:
    """Add one to each domain's version, in the caller's transaction."""
    conn = session.connection()
    t = DataVersion.__table__
    for d in domains:
        r = conn.execute(update(t).where(t.c.domain == d).values(version=t.c.version + 1, changed_at=now_utc()))
        if r.rowcount == 0:
            try:
                with conn.begin_nested():
                    conn.execute(t.insert().values(domain=d, version=1, changed_at=now_utc()))
            except IntegrityError:                     # another process inserted it first
                conn.execute(update(t).where(t.c.domain == d).values(version=t.c.version + 1, changed_at=now_utc()))


def current(session: Session, domains: tuple[str, ...] | list[str]) -> str:
    """'attendance:12,hr:7' for the given domains (0 for a domain never changed)."""
    t = DataVersion.__table__
    got = dict(session.execute(select(t.c.domain, t.c.version).where(t.c.domain.in_(list(domains)))).all())
    return ",".join(f"{d}:{got.get(d, 0)}" for d in sorted(domains))


def cached(session: Session, key: str, domains: tuple[str, ...] | list[str], compute: Callable[[], object],
           *, shared: bool = True) -> tuple[object, str]:
    versions = current(session, domains)
    local_key = f"{session.get_bind().url}|{key}"          # one process may talk to more than one database (tests)
    with _lock:
        hit = _local.get(local_key)
        if hit and hit[0] == versions:
            _local.move_to_end(local_key)
            return hit[1], "hit"
    if shared:
        row = session.get(AggCache, key)
        if row is not None and row.versions == versions:
            _remember(local_key, versions, row.payload)
            return row.payload, "stored"
    started = time.perf_counter()
    value = compute()
    ms = int((time.perf_counter() - started) * 1000)
    _remember(local_key, versions, value)
    if shared:
        _store(session, key, versions, value, ms)
    return value, "computed"


def _remember(key: str, versions: str, value: object) -> None:
    with _lock:
        _local[key] = (versions, value)
        _local.move_to_end(key)
        while len(_local) > _LOCAL_MAX:
            _local.popitem(last=False)


def _store(session: Session, key: str, versions: str, value: object, ms: int) -> None:
    """Upsert into ops.agg_cache in its own savepoint: a failed cache write never fails the request."""
    t = AggCache.__table__
    conn = session.connection()
    try:
        with conn.begin_nested():
            r = conn.execute(update(t).where(t.c.key == key).values(versions=versions, payload=value,
                                                                      computed_at=now_utc(), compute_ms=ms))
            if r.rowcount == 0:
                conn.execute(t.insert().values(key=key, versions=versions, payload=value, computed_at=now_utc(),
                                               compute_ms=ms))
    except Exception:              # noqa: BLE001 - cache is never the source of truth
        pass


def clear_local() -> None:
    with _lock:
        _local.clear()
