"""Pocket HRMS Staff & Employee Management endpoints (read-only Pocket HRMS sync + directory/profile/attendance)."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from api.deps import get_db, get_settings, require
from core.config import Settings
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.autosync import LOCK_NAME
from integrations.pockethrms.daysync import sync_day_status, sync_holidays
from integrations.pockethrms.sync import (
    get_attendance_overview,
    get_dashboard_and_directory,
    get_employee_profile,
    get_sync_status,
    sync_attendance,
    sync_employees,
)
from security.audit import record_activity
from security.permissions import Perm, Principal

router = APIRouter(prefix="/staff", tags=["staff"])
_IST = timezone(timedelta(hours=5, minutes=30))


@contextmanager
def _exclusive(settings: Settings):
    """'Sync now' shares the scheduled job's cross-process lock: two Pocket HRMS syncs never run at the same time."""
    from daily.jobs import JobLocked, job_lock

    try:
        lock = job_lock(settings, LOCK_NAME)
        lock.__enter__()
    except JobLocked:
        raise HTTPException(status.HTTP_409_CONFLICT, "A Pocket HRMS sync is already running; try again in a minute.") from None
    try:
        yield
    finally:
        lock.__exit__(None, None, None)


def _default_att_date() -> date:
    # Default to yesterday IST (consistent with daily attendance), or today if desired.
    return datetime.now(_IST).date() - timedelta(days=1)


class SyncAttendanceIn(BaseModel):
    from_date: date | None = None
    to_date: date | None = None
    employee_code: str | None = None


class SyncAllIn(BaseModel):
    from_date: date | None = None
    to_date: date | None = None


@router.get("/dashboard")
def staff_dashboard(
    q: str = Query(default=""),
    department: str = Query(default=""),
    designation: str = Query(default=""),
    hod: str = Query(default=""),
    location: str = Query(default=""),
    status_filter: str = Query(default="ACTIVE", alias="status"),
    category: str = Query(default=""),
    sort_by: str = Query(default="code"),
    sort_dir: str = Query(default="asc"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
    _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
    db: Session = Depends(get_db),
) -> dict:
    token_ok = AuthenticationManager().is_configured
    return get_dashboard_and_directory(
        db,
        q=q,
        department=department,
        designation=designation,
        hod=hod,
        location=location,
        status=status_filter,
        category=category,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=page,
        page_size=page_size,
        token_configured=token_ok,
    )


@router.get("/employees/{code}")
def staff_employee_profile(
    code: str,
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
    db: Session = Depends(get_db),
) -> dict:
    end_d = to_date or datetime.now(_IST).date()
    start_d = from_date or (end_d - timedelta(days=13))
    if end_d < start_d:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "to_date must not be before from_date.")
    try:
        return get_employee_profile(db, code, from_date=start_d, to_date=end_d)
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None


@router.get("/attendance")
def staff_attendance_overview(
    from_date: date | None = Query(default=None),
    to_date: date | None = Query(default=None),
    q: str = Query(default=""),
    department: str = Query(default=""),
    location: str = Query(default=""),
    punch_state: str = Query(default=""),
    limit: int = Query(default=5000, ge=1, le=20000),
    _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
    db: Session = Depends(get_db),
) -> dict:
    """`limit` caps the records returned (P7c: a whole month for 2,500 employees was a 38 MB response); the summary
    counts always cover every record, and `records_truncated` says when the list was cut."""
    end_d = to_date or _default_att_date()
    start_d = from_date or end_d
    if end_d < start_d:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "to_date must not be before from_date.")
    out = get_attendance_overview(
        db,
        from_date=start_d,
        to_date=end_d,
        q=q,
        department=department,
        location=location,
        punch_state=punch_state,
    )
    out["records_truncated"] = len(out["records"]) > limit
    out["records"] = out["records"][:limit]
    return out


@router.get("/sync/status")
def staff_sync_status(
    _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
    db: Session = Depends(get_db),
) -> dict:
    return get_sync_status(db, token_configured=AuthenticationManager().is_configured, limit=15)


def _map_routing_master(db: Session) -> str:
    from workforce.ho_automap import run_if_on

    return run_if_on(db)


@router.post("/sync/employees")
def staff_sync_employees(
    principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict:
    with _exclusive(settings):
        outcome = sync_employees(db, principal.username)
        if outcome.status == "SUCCESS":
            _map_routing_master(db)
    record_activity(
        db,
        "POCKET_SYNC_EMPLOYEES",
        outcome.status,
        username=principal.username,
        detail={"fetched": outcome.records_fetched, "inserted": outcome.records_inserted, "updated": outcome.records_updated},
    )
    return outcome.to_dict()


@router.post("/sync/attendance")
def staff_sync_attendance(
    body: SyncAttendanceIn = SyncAttendanceIn(),
    principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict:
    end_d = body.to_date or _default_att_date()
    start_d = body.from_date or end_d
    if end_d < start_d:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "to_date must not be before from_date.")
    with _exclusive(settings):
        outcome = sync_attendance(db, start_d, end_d, principal.username, employee_code=body.employee_code)
    record_activity(
        db,
        "POCKET_SYNC_ATTENDANCE",
        outcome.status,
        username=principal.username,
        detail={"from": start_d.isoformat(), "to": end_d.isoformat(), "fetched": outcome.records_fetched},
    )
    return outcome.to_dict()


@router.post("/sync")
def staff_sync_all(
    body: SyncAllIn = SyncAllIn(),
    principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict:
    """Employee master, then attendance and day status. With no dates it takes yesterday and today (IST), the same
    window as the 10-minute auto-sync, so "Sync now" brings in this morning's punches."""
    if body.from_date is None and body.to_date is None:
        end_d = datetime.now(_IST).date()
        start_d = end_d - timedelta(days=1)
    else:
        end_d = body.to_date or _default_att_date()
        start_d = body.from_date or end_d
    if end_d < start_d:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "to_date must not be before from_date.")
    with _exclusive(settings):
        emp_out = sync_employees(db, principal.username)
        mapped = _map_routing_master(db) if emp_out.status == "SUCCESS" else None
        att_out = (
            sync_attendance(db, start_d, end_d, principal.username)
            if emp_out.status == "SUCCESS"
            else None
        )
        day_out = sync_day_status(db, start_d, end_d, principal.username) if emp_out.status == "SUCCESS" else None
    record_activity(
        db,
        "POCKET_SYNC_FULL",
        "SUCCESS" if (emp_out.status == "SUCCESS" and att_out and att_out.status == "SUCCESS") else "FAILED",
        username=principal.username,
        detail={"from": start_d.isoformat(), "to": end_d.isoformat()},
    )
    return {
        "employee_sync": emp_out.to_dict(),
        "attendance_sync": att_out.to_dict() if att_out else None,
        "day_status_sync": day_out.to_dict() if day_out else None,          # P11: reported, does not decide "status"
        "routing_master": mapped,                                           # "off" unless HR switched mapping on
        "status": "SUCCESS" if (emp_out.status == "SUCCESS" and att_out and att_out.status == "SUCCESS") else "FAILED",
    }


@router.post("/sync/day-status")
def staff_sync_day_status(
    body: SyncAttendanceIn = SyncAttendanceIn(),
    principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict:
    """Pocket HRMS Get Attendance (day status, shift, applications) for a date range (default yesterday IST)."""
    end_d = body.to_date or _default_att_date()
    start_d = body.from_date or end_d
    if end_d < start_d:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "to_date must not be before from_date.")
    if (end_d - start_d).days > 92:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose at most 93 days at a time.")
    with _exclusive(settings):
        outcome = sync_day_status(db, start_d, end_d, principal.username, employee_code=body.employee_code)
    record_activity(db, "POCKET_SYNC_DAY_STATUS", outcome.status, username=principal.username,
                    detail={"from": start_d.isoformat(), "to": end_d.isoformat(), "fetched": outcome.records_fetched})
    return outcome.to_dict()


class SyncHolidaysIn(BaseModel):
    year: int | None = None


@router.post("/sync/holidays")
def staff_sync_holidays(
    body: SyncHolidaysIn = SyncHolidaysIn(),
    principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict:
    if body.year is not None and not 2000 <= body.year <= 2100:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Year must be between 2000 and 2100.")
    with _exclusive(settings):
        outcome = sync_holidays(db, body.year, principal.username)
    record_activity(db, "POCKET_SYNC_HOLIDAYS", outcome.status, username=principal.username, detail={"year": body.year})
    return outcome.to_dict()


@router.get("/employees/{code}/punch-status")
def staff_punch_status(code: str, _: Principal = Depends(require(Perm.VIEW_INSIGHTS))) -> dict:
    """Live from Pocket HRMS Get Punch Status: is the person punched in right now? Not stored. A failure is reported as
    unavailable with the error kind only (never the token or the raw response)."""
    from integrations.pockethrms.client import PocketHRMSClient
    from integrations.pockethrms.errors import PocketHRMSError

    code = code.strip().upper()
    if not code or len(code) > 50:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid employee code.")
    if not AuthenticationManager().is_configured:
        return {"code": code, "available": False, "reason": "Pocket HRMS token is not configured on this server."}
    try:
        punched_in = PocketHRMSClient(max_retries=0).punch_status.fetch(code)
    except PocketHRMSError as exc:
        return {"code": code, "available": False, "reason": f"Pocket HRMS did not answer ({exc.kind})."}
    return {"code": code, "available": True, "punched_in": punched_in,
            "checked_at": datetime.now(_IST).isoformat(timespec="seconds")}


@router.post("/sync/reporting-lines")
def staff_sync_reporting_lines(principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)),
                               settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> dict:
    from integrations.pockethrms.mastersync import sync_reporting_lines

    with _exclusive(settings):
        outcome = sync_reporting_lines(db, principal.username)
    record_activity(db, "POCKET_SYNC_REPORTING_LINES", outcome.status, username=principal.username)
    return outcome.to_dict()


@router.post("/sync/lookups")
def staff_sync_lookups(principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)),
                       settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> dict:
    from integrations.pockethrms.mastersync import sync_lookups

    with _exclusive(settings):
        outcome = sync_lookups(db, principal.username)
    record_activity(db, "POCKET_SYNC_LOOKUPS", outcome.status, username=principal.username)
    return outcome.to_dict()


@router.get("/lookups")
def staff_lookups(_: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    """Pocket HRMS official lists (Get Categories, Get Combo Values), grouped by field, plus the local routing-master
    values that are not on them (data-quality items, never changed automatically)."""
    from integrations.pockethrms.mastersync import lookup_gaps
    from sqlalchemy import select as _select

    from database.models.staff import PocketLookup

    rows = list(db.scalars(_select(PocketLookup).order_by(PocketLookup.field, PocketLookup.name)))
    fields: dict[str, list] = {}
    for r in rows:
        fields.setdefault(r.field, []).append({"id": r.item_id, "name": r.name,
                                               "missing_since": r.missing_since.isoformat() if r.missing_since else None})
    return {"synced": bool(rows), "fields": fields, "gaps": lookup_gaps(db)}
