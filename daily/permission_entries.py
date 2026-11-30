"""Permissions typed in by HR instead of uploading the Pocket HRMS Permission Report (Pocket HRMS has no permission API).

Entries become the same `permissions.Permission` objects the file parser produces, so the counting rules treat them
exactly like rows of the file: an approved window excuses late arrival / early leaving inside it; a pending one is only
shown. A day with no entries behaves exactly as before. Marking a day "complete" (all its permissions entered, possibly
none) counts like an uploaded Permission Report for the "wait for the Permission Report" email rule.
"""

from __future__ import annotations

import re
from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from daily import permissions
from database.models.daily import Employee, PermissionDayStatus, PermissionEntry
from database.models.staff import PocketEmployee
from security.audit import record_activity

STATUSES = (permissions.APPROVED, permissions.PENDING)
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


class EntryError(ValueError):
    """Shown to the user as-is."""


def entries(session: Session, day: date) -> list[PermissionEntry]:
    return list(session.scalars(select(PermissionEntry).where(PermissionEntry.report_date == day)
                                .order_by(PermissionEntry.employee_code, PermissionEntry.start)))


def is_complete(session: Session, day: date) -> bool:
    row = session.get(PermissionDayStatus, day)
    return bool(row and row.complete)


def permission_day(session: Session, day: date) -> permissions.PermissionDay | None:
    """The entries of one day as the parser's PermissionDay; None when HR typed none."""
    rows = entries(session, day)
    if not rows:
        return None
    return permissions.PermissionDay([permissions.Permission(code=r.employee_code, day=r.report_date, start=r.start,
                                                             end=r.end, status=r.status) for r in rows])


def _known_codes(session: Session, codes: set[str]) -> set[str]:
    if not codes:
        return set()
    found = {c.upper() for (c,) in session.execute(select(Employee.code).where(Employee.code.in_(codes)))}
    found |= {c.upper() for (c,) in session.execute(select(PocketEmployee.code).where(PocketEmployee.code.in_(codes)))}
    return found


def validate(session: Session, rows: list[dict]) -> list[dict]:
    clean, problems = [], []
    for n, r in enumerate(rows, start=1):
        code = str(r.get("employee_code") or "").strip().upper()
        start, end = str(r.get("start") or "").strip(), str(r.get("end") or "").strip()
        status = str(r.get("status") or permissions.APPROVED).strip().upper()
        if not code:
            problems.append(f"Row {n}: employee code is empty.")
        elif not _TIME.match(start) or not _TIME.match(end):
            problems.append(f"Row {n} ({code}): times must be HH:MM (24-hour).")
        elif start >= end:
            problems.append(f"Row {n} ({code}): the window must end after it starts.")
        elif status not in STATUSES:
            problems.append(f"Row {n} ({code}): status must be Approved or Pending.")
        else:
            clean.append({"employee_code": code, "start": start, "end": end, "status": status})
    unknown = sorted({r["employee_code"] for r in clean} - _known_codes(session, {r["employee_code"] for r in clean}))
    if unknown:
        problems.append("Unknown employee code(s): " + ", ".join(unknown) + ".")
    if problems:
        raise EntryError(" ".join(problems))
    return clean


def save(session: Session, day: date, rows: list[dict], complete: bool, actor: str) -> dict:
    """Replace the day's entries and its completeness; audited (codes and counts only)."""
    clean = validate(session, rows)
    session.execute(delete(PermissionEntry).where(PermissionEntry.report_date == day))
    session.add_all([PermissionEntry(report_date=day, entered_by=actor, **r) for r in clean])
    status = session.get(PermissionDayStatus, day)
    if status is None:
        session.add(PermissionDayStatus(report_date=day, complete=complete, updated_by=actor))
    else:
        status.complete, status.updated_by = complete, actor
    session.flush()
    record_activity(session, "PERMISSION_ENTRY", "SUCCESS", username=actor,
                    detail={"date": day.isoformat(), "entries": len(clean), "complete": complete,
                            "codes": sorted({r["employee_code"] for r in clean})})
    return {"entries": len(clean), "complete": complete}


def as_dict(row: PermissionEntry) -> dict:
    return {"employee_code": row.employee_code, "start": row.start, "end": row.end, "status": row.status,
            "entered_by": row.entered_by}
