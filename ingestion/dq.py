"""Data-quality checks with a life cycle (blueprint 8.2): every finding is an ingest.dq_issue row that opens, is seen
again, and closes by itself when its cause goes away (resolved_by "auto"), or is closed by HR with a note.

    run_checks(session)  ->  {"open": n, "opened": n, "resolved": n}

The checks here are state checks (the master, punches, source freshness). Event checks (DUPLICATE_FILE,
PARTIAL_ANSWER) are raised by the landing layer and never close by themselves: HR dismisses them.
"""

from __future__ import annotations

import hashlib
import re
from datetime import timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.timeutils import now_utc, today_ist
from database.models.platform import DqIssue, IngestBatch, IngestSource
from database.models.staff import PocketAttendance, PocketEmployee

STATE_RULES = ("SAME_PERSON", "PLACEHOLDER", "SPELLING", "LOOK_ALIKE", "UNKNOWN_CODE", "OUT_BEFORE_IN", "STALE_SOURCE")
LOOKBACK_DAYS = 7
MAX_DAY_HOURS = 20


def _value_key(kind: str, detail: str) -> str:
    """A stable key for value findings (SPELLING, LOOK_ALIKE): the counts in the text change, the values do not."""
    return f"{kind}:" + hashlib.sha256(re.sub(r"\d+", "#", detail).encode("utf-8")).hexdigest()[:20]


def _aware(ts):
    return ts.replace(tzinfo=timezone.utc) if ts is not None and ts.tzinfo is None else ts


def findings(session: Session) -> list[tuple[str, str, dict]]:
    """(rule, entity key, detail) for every state check that fails now."""
    from command_centre.service import data_checks

    out: list[tuple[str, str, dict]] = []
    for row in data_checks(session):
        key = row["code"] if row["code"] != "-" else _value_key(row["kind"], row["detail"])
        out.append((row["kind"], key, {"code": row["code"], "detail": row["detail"]}))

    since = today_ist() - timedelta(days=LOOKBACK_DAYS)
    for code, n in session.execute(
            select(PocketAttendance.employee_code, func.count())
            .where(PocketAttendance.attendance_date >= since,
                   PocketAttendance.employee_code.not_in(select(PocketEmployee.code)))
            .group_by(PocketAttendance.employee_code)):
        out.append(("UNKNOWN_CODE", code, {"code": code, "days": n, "since": since.isoformat()}))

    for code, day, t_in, t_out in session.execute(
            select(PocketAttendance.employee_code, PocketAttendance.attendance_date, PocketAttendance.in_at,
                   PocketAttendance.out_at)
            .where(PocketAttendance.attendance_date >= since, PocketAttendance.in_at.is_not(None),
                   PocketAttendance.out_at.is_not(None))):
        hours = (_aware(t_out) - _aware(t_in)).total_seconds() / 3600
        if hours < 0 or hours > MAX_DAY_HOURS:
            out.append(("OUT_BEFORE_IN", f"{code}|{day.isoformat()}",
                        {"code": code, "day": day.isoformat(), "hours": round(hours, 2)}))

    now = now_utc()
    last_ok = {s: _aware(t) for s, t in session.execute(
        select(IngestBatch.source, func.max(IngestBatch.finished_at)).where(IngestBatch.status == "OK")
        .group_by(IngestBatch.source))}
    for src in session.scalars(select(IngestSource).where(IngestSource.active.is_(True),
                                                          IngestSource.stale_after_hours.is_not(None))):
        last = last_ok.get(src.name)
        if isinstance(last, str):                       # SQLite: an aggregate of a typed column comes back as text
            from datetime import datetime
            last = _aware(datetime.fromisoformat(last))
        if last is None or now - last > timedelta(hours=src.stale_after_hours):
            out.append(("STALE_SOURCE", src.name, {"source": src.name, "last_ok": last.isoformat() if last else None,
                                                   "expected_hours": src.stale_after_hours}))
    return out


def run_checks(session: Session) -> dict:
    """Open or touch an issue per finding; close ("auto") the open state issues not found this time."""
    from ingestion import registry
    from ingestion.landing import _issue

    if session.get(IngestSource, registry.SOURCES[0].name) is None:
        registry.sync(session)
    found = findings(session)
    seen = {(r, k[:200]) for r, k, _ in found}
    before = {(i.rule, i.entity_key) for i in session.scalars(select(DqIssue).where(DqIssue.status == "OPEN"))}
    for rule, key, detail in found:
        _issue(session, rule, key[:200], detail)
    session.flush()
    resolved = 0
    ts = now_utc()
    for issue in session.scalars(select(DqIssue).where(DqIssue.status == "OPEN", DqIssue.rule.in_(STATE_RULES))):
        if (issue.rule, issue.entity_key) not in seen:
            issue.status, issue.resolved_at, issue.resolved_by = "RESOLVED", ts, "auto"
            resolved += 1
    session.flush()
    open_now = session.scalar(select(func.count()).select_from(DqIssue).where(DqIssue.status == "OPEN")) or 0
    return {"open": open_now, "opened": len(seen - before), "resolved": resolved}


def set_status(session: Session, issue_id: int, status: str, actor: str, note: str | None) -> DqIssue | None:
    """HR closes an issue by hand: RESOLVED (fixed at the source) or DISMISSED (not a problem); OPEN reopens it."""
    if status not in ("OPEN", "RESOLVED", "DISMISSED"):
        raise ValueError("status must be OPEN, RESOLVED or DISMISSED")
    issue = session.get(DqIssue, issue_id)
    if issue is None:
        return None
    issue.status, issue.note = status, (note[:500] if note else None)
    if status == "OPEN":
        issue.resolved_at = issue.resolved_by = None
    else:
        issue.resolved_at, issue.resolved_by = now_utc(), actor[:100]
    session.flush()
    return issue
