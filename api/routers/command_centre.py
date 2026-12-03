"""APIS HR Command Centre and Sync Centre (read-only). Manual sync stays on POST /api/v1/staff/sync* (shared lock)."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.deps import get_db, get_settings, require
from command_centre import live
from command_centre import service as cc
from core.config import Settings
from core.timeutils import today_ist
from daily.settings_store import get_rules
from daily.service import current_upload
from database.models.daily import EmployeeDay
from database.models.staff import PocketEmployee
from integrations.pockethrms.auth import AuthenticationManager
from security.permissions import Perm, Principal

router = APIRouter(tags=["command-centre"])
MAX_ROWS = 2000
M1_STATUSES = {"PRESENT", "MISSING_PUNCH", "ON_DUTY", "WFH", "HALF_DAY", "LEAVE", "ABSENT", "WEEK_OFF", "HOLIDAY", "NOT_TRACKED"}
M1_FLAGS = {"LATE", "LEFT_EARLY", "SHORT_HOURS", "PERMISSION_PENDING", "ON_DUTY_PENDING"}


@router.get("/command-centre")
def command_centre(day: date | None = Query(None, alias="date"), _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
                   db: Session = Depends(get_db)) -> dict:
    """Everything on the Command Centre in one call; `date` shows the latest processed day on or before it."""
    return cc.summary(db, AuthenticationManager().is_configured, day)


@router.get("/command-centre/attendance")
def attendance_people(day: date | None = Query(None, alias="date"), status_: str = Query("", alias="status"), flag: str = "",
                      hod: str = "", location: str = "", manager: str = "", _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
                      db: Session = Depends(get_db)) -> dict:
    """The people behind a Module 1 number (e.g. Absent, Missing punch, Late) for one processed day."""
    if status_ and status_ not in M1_STATUSES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown status.")
    if flag and flag not in M1_FLAGS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown flag.")
    m1 = cc.m1_attendance(db)
    if day is None:
        if m1 is None:
            return {"date": None, "source": cc.M1_SOURCE, "rows": []}
        day = date.fromisoformat(m1["date"])
    up = current_upload(db, day)
    if up is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{day:%d-%b-%Y} has not been processed.")
    q = select(EmployeeDay).where(EmployeeDay.upload_id == up.upload_id)
    if status_:
        q = q.where(EmployeeDay.status == status_)
    if hod:
        q = q.where(EmployeeDay.hod_name == hod)
    if manager:
        q = q.where(EmployeeDay.reporting_manager == manager) if manager != cc.NO_MANAGER else \
            q.where((EmployeeDay.reporting_manager.is_(None)) | (EmployeeDay.reporting_manager == ""))
    locs = {e.code: e.location for e in db.scalars(select(PocketEmployee))} if location else {}
    rows = []
    for e in db.scalars(q.order_by(EmployeeDay.hod_name, EmployeeDay.employee_code)):
        flags = (e.flags or "").split(",") if e.flags else []
        if flag and flag not in flags:
            continue
        if location and (locs.get(e.employee_code.strip().upper()) or cc.NO_LOCATION) != location:
            continue
        rows.append({"code": e.employee_code, "name": e.employee_name, "department": e.department, "hod": e.hod_name,
                     "status": e.status, "in": e.in_time, "out": e.out_time, "late_minutes": e.late_minutes,
                     "early_minutes": e.early_minutes, "flags": flags, "permission": e.permission, "on_duty": e.on_duty})
    return {"date": day.isoformat(), "source": cc.M1_SOURCE, "filter": {"status": status_ or None, "flag": flag or None,
            "hod": hod or None, "location": location or None, "manager": manager or None}, "total": len(rows), "rows": rows[:MAX_ROWS]}


@router.get("/command-centre/workforce")
def workforce_people(department: str = "", location: str = "", hod: str = "", category: str = "",
                     state: str = Query("active", pattern="^(active|inactive|all)$"),
                     _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    """The employees behind a workforce number (department, location, HOD or category), from Pocket HRMS."""
    rows = []
    for e in db.scalars(select(PocketEmployee).order_by(PocketEmployee.code)):
        active = e.is_active and e.missing_since is None
        if (state == "active" and not active) or (state == "inactive" and active):
            continue
        if department and (e.department or "Not set") != department:
            continue
        if location and (e.location or "Not set") != location:
            continue
        if hod and (e.hod_name or "Not set") != hod:
            continue
        if category and (e.category or "Not set") != category:
            continue
        rows.append({"code": e.code, "name": e.name, "department": e.department, "designation": e.designation,
                     "location": e.location, "hod": e.hod_name, "category": e.category, "status": e.emp_status})
    return {"source": "Pocket HRMS Employee Master", "total": len(rows), "rows": rows[:MAX_ROWS]}


@router.get("/command-centre/conflicts")
def conflicts(kind: str = "", _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    rows = cc.conflict_list(db, kind or None)
    return {"source": "Workforce data check (Pocket HRMS vs local masters)", "total": len(rows), "rows": rows[:MAX_ROWS]}


@router.get("/sync-centre")
def sync_centre(limit: int = Query(50, ge=1, le=200), _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
                db: Session = Depends(get_db)) -> dict:
    return {**cc.sync_status(db, AuthenticationManager().is_configured), "history": cc.sync_history(db, limit)}


def _late_after(db: Session, settings: Settings) -> str:
    r = get_rules(db, settings)
    return r.flexi_until or r.late_after               # same rule as Module 1: late after the latest allowed punch-in


@router.get("/command-centre/live")
def live_today(category: str = Query("", max_length=300), group: str = Query("location", pattern="^(location|department|manager|category)$"),
               _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), settings: Settings = Depends(get_settings),
               db: Session = Depends(get_db)) -> dict:
    """Today from the Pocket HRMS APIs: who is in, who left, on leave / on duty, not punched in yet, late; by group.
    category: "" = Head Office and Plant, "all" = everyone, or a comma-separated list."""
    return live.live_today(db, today_ist(), _late_after(db, settings), live.parse_categories(category), group,
                           settings.jobs.pocket_sync_minutes or None)


@router.get("/command-centre/live/people")
def live_people(state: str = Query("", pattern="^(|in_office|left|on_duty|leave|off|not_in)$"), category: str = Query("", max_length=300),
                group: str = Query("", pattern="^(|location|department|manager|category)$"), name: str = Query("", max_length=200),
                late: bool = False, arrived: str = Query("", max_length=20), _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
                settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> dict:
    """The people behind a live number (arrived = an arrival bin label from /command-centre/live)."""
    if arrived and arrived not in live.BUCKET_LABELS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown arrival window.")
    out = live.live_people(db, today_ist(), _late_after(db, settings), state, live.parse_categories(category), group, name, late,
                           arrived)
    return {**out, "rows": out["rows"][:MAX_ROWS]}


@router.get("/command-centre/people-events")
def people_events(_: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    """Joiners and leavers of the last 30 days, people serving notice, work anniversaries this week, next holidays."""
    return live.people_events(db, today_ist())
