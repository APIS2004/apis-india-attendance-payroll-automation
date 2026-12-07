"""Session hooks that every write goes through (installed once, for every Session):

- row history: changes to master and hand-typed tables are written to audit.row_change (old and new values, the
  actor, sensitive values masked). Bulk derived tables (a day's attendance rows, Bizom calls) are not: their source is
  the landed batch (ingest.*), which is their history.
- data versions: the domains a transaction changed are bumped once at commit (ops.data_version); caches key on them,
  so a stale cached answer is never served.

The actor: `session.info["actor"]` (the API puts the signed-in user there), else the context variable that jobs set
with `acting_as("job:<name>")`, else "system".
"""

from __future__ import annotations

import contextvars
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import event, inspect, insert
from sqlalchemy.orm import Session

_actor: contextvars.ContextVar[str] = contextvars.ContextVar("apis_actor", default="system")

AUDITED_TABLES = frozenset({
    "employee", "permission_entry", "app_setting", "mail_recipient", "sales_employee", "payroll_employee",
    "app_user", "user_role", "role_permission", "user_department_access", "app_role", "dq_issue", "payroll_run",
    "embedding_model", "eval_case",
})
MASKED = frozenset({"password_hash", "bank_account", "ifsc", "pan", "uan", "pf_number", "esi_number", "aadhaar"})
NOISE = frozenset({"updated_at", "last_login_at", "failed_login_count", "locked_until", "row_version", "synced_at",
                   "last_seen_at", "seen_count"})
# schema -> data domain for cache versions; tables outside these (audit, ops) never invalidate caches
DOMAIN_OF_SCHEMA = {"hr": "hr", "attendance": "attendance", "sales": "sales", "payroll": "payroll", "comms": "comms",
                    "ref": "ref", "security": "security", "ingest": "ingest", "ai": "ai"}
_SKIP_VERSION_TABLES = frozenset({"data_version", "agg_cache", "latency_daily", "answer_cache", "outbox"})


def current_actor() -> str:
    return _actor.get()


def set_actor(name: str) -> contextvars.Token:
    return _actor.set(name or "system")


@contextmanager
def acting_as(name: str):
    token = _actor.set(name or "system")
    try:
        yield
    finally:
        _actor.reset(token)


def _plain(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return f"<{len(bytes(v))} bytes>"
    return v


def _value(col: str, v):
    if v is None:
        return None
    return "***" if col in MASKED or "secret" in col or "token" in col else _plain(v)


def _key(obj) -> str:
    ident = inspect(obj).identity
    if ident is None:
        mapper = inspect(obj).mapper
        ident = tuple(getattr(obj, c.key) for c in mapper.primary_key)
    return "|".join(str(x) for x in ident)


def _row_changes(session: Session) -> list[dict]:
    out: list[dict] = []
    actor = session.info.get("actor") or current_actor()
    for obj, action in [(o, "INSERT") for o in session.new] + [(o, "UPDATE") for o in session.dirty] + \
                       [(o, "DELETE") for o in session.deleted]:
        table = getattr(obj, "__table__", None)
        if table is None or table.name not in AUDITED_TABLES:
            continue
        state = inspect(obj)
        old: dict = {}
        new: dict = {}
        for attr in state.mapper.column_attrs:
            col = attr.key
            hist = state.attrs[col].history
            if action == "INSERT":
                new[col] = _value(col, getattr(obj, col))
            elif action == "DELETE":
                old[col] = _value(col, hist.unchanged[0] if hist.unchanged else (hist.deleted[0] if hist.deleted else None))
            elif hist.has_changes() and col not in NOISE:
                old[col] = _value(col, hist.deleted[0] if hist.deleted else None)
                new[col] = _value(col, hist.added[0] if hist.added else None)
        if action == "UPDATE" and not new:
            continue
        out.append({"table_name": table.name, "row_key": _key(obj)[:200], "action": action,
                    "old": old or None, "new": new or None, "actor": actor[:100],
                    "batch_id": session.info.get("ingest_batch_id")})
    return out


def _domains(session: Session) -> set[str]:
    found = set()
    for obj in list(session.new) + list(session.dirty) + list(session.deleted):
        table = getattr(obj, "__table__", None)
        if table is not None and table.name not in _SKIP_VERSION_TABLES:
            d = DOMAIN_OF_SCHEMA.get(table.schema or "")
            if d:
                found.add(d)
    return found


def _after_flush(session: Session, flush_context) -> None:
    from core.timeutils import now_utc
    from database.models.platform import RowChange

    session.info.setdefault("changed_domains", set()).update(_domains(session))
    rows = _row_changes(session)
    if rows:
        ts = now_utc()
        session.connection().execute(insert(RowChange.__table__), [{**r, "occurred_at": ts} for r in rows])


def _orm_execute(state) -> None:
    """Bulk UPDATE / DELETE statements (session.execute(update(...))) change data without a flush."""
    if state.is_update or state.is_delete:
        mapper = state.bind_mapper
        table = getattr(mapper, "local_table", None) if mapper is not None else None
        if table is not None and table.name not in _SKIP_VERSION_TABLES:
            d = DOMAIN_OF_SCHEMA.get(table.schema or "")
            if d:
                state.session.info.setdefault("changed_domains", set()).add(d)


def _before_commit(session: Session) -> None:
    session.flush()                  # commit flushes after this event: flush now so every change is counted
    domains = session.info.pop("changed_domains", None)
    if domains:
        from dataplatform.versions import bump
        bump(session, *sorted(domains))


def _after_rollback(session: Session) -> None:
    session.info.pop("changed_domains", None)


_installed = False


def install() -> None:
    global _installed
    if _installed:
        return
    event.listen(Session, "after_flush", _after_flush)
    event.listen(Session, "do_orm_execute", _orm_execute)
    event.listen(Session, "before_commit", _before_commit)
    event.listen(Session, "after_soft_rollback", lambda s, prev: _after_rollback(s))
    _installed = True
