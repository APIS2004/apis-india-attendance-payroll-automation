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


@router.post("/sync/employees")
def staff_sync_employees(
    principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> dict:
    with _exclusive(settings):
        outcome = sync_employees(db, principal.username)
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
    end_d = body.to_date or _default_att_date()
    start_d = body.from_date or end_d
    if end_d < start_d:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "to_date must not be before from_date.")
    with _exclusive(settings):
        emp_out = sync_employees(db, principal.username)
        att_out = (
            sync_attendance(db, start_d, end_d, principal.username)
            if emp_out.status == "SUCCESS"
            else None
        )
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
        "status": "SUCCESS" if (emp_out.status == "SUCCESS" and att_out and att_out.status == "SUCCESS") else "FAILED",
    }
