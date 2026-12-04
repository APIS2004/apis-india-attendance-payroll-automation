"""APIS HR Command Centre and Sync Centre (read-only). Manual sync stays on POST /api/v1/staff/sync* (shared lock)."""

from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.deps import get_db, get_settings, require
from command_centre import live
from command_centre import service as cc
from core.config import Settings
from core.timeutils import today_ist
from daily.settings_store import get_command_centre_settings, get_rules, save_command_centre_settings
from daily.service import current_upload
from database.models.daily import EmployeeDay
from database.models.staff import PocketEmployee
from integrations.pockethrms.auth import AuthenticationManager
from security.audit import record_activity
from security.permissions import Perm, Principal

router = APIRouter(tags=["command-centre"])
MAX_ROWS = 2000
M1_STATUSES = {"PRESENT", "MISSING_PUNCH", "ON_DUTY", "WFH", "HALF_DAY", "LEAVE", "ABSENT", "WEEK_OFF", "HOLIDAY", "NOT_TRACKED"}
M1_FLAGS = {"LATE", "LEFT_EARLY", "SHORT_HOURS", "PERMISSION_PENDING", "ON_DUTY_PENDING"}


@router.get("/command-centre")
def command_centre(day: date | None = Query(None, alias="date"), sales_day: date | None = Query(None, alias="sales_date"),
                   _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    """Everything on the Command Centre in one call; `date` shows the latest processed day on or before it, and
    `sales_date` does the same for Field Sales alone (default: follows `date`)."""
    return cc.summary(db, AuthenticationManager().is_configured, day, sales_day=sales_day)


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
        if any(want and live.canon(have or "Not set") != live.canon(want)          # spelling variants match too
               for want, have in ((department, e.department), (location, e.location), (hod, e.hod_name), (category, e.category))):
            continue
        rows.append({"code": e.code, "name": e.name, "department": e.department, "designation": e.designation,
                     "location": e.location, "hod": e.hod_name, "category": e.category, "status": e.emp_status})
    return {"source": "Pocket HRMS Employee Master", "total": len(rows), "rows": rows[:MAX_ROWS]}


@router.get("/command-centre/conflicts")
def conflicts(kind: str = "", _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    rows = cc.conflict_list(db, kind or None)
    source = ("Data check (Pocket HRMS employee master)" if kind in ("SAME_PERSON", "PLACEHOLDER", "SPELLING", "LOOK_ALIKE")
              else "Workforce data check (Pocket HRMS vs local masters)")
    return {"source": source, "total": len(rows), "rows": rows[:MAX_ROWS]}


@router.get("/sync-centre")
def sync_centre(limit: int = Query(50, ge=1, le=200), _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
                db: Session = Depends(get_db)) -> dict:
    return {**cc.sync_status(db, AuthenticationManager().is_configured), "history": cc.sync_history(db, limit)}


def _late_after(db: Session, settings: Settings) -> str:
    r = get_rules(db, settings)
    return r.flexi_until or r.late_after               # same rule as Module 1: late after the latest allowed punch-in


def _scope(db: Session, category: str) -> live.Scope:
    return live.parse_scope(category, get_command_centre_settings(db)["pocket_sales_codes"])


def _day(raw: str | None, today: date) -> date | None:
    if not raw:
        return None
    try:
        d = date.fromisoformat(raw)
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Give the day as YYYY-MM-DD.") from None
    if d > today:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "That day has not happened yet.")
    return d


GROUP_PATTERN = "^(location|department|manager|category)$"


@router.get("/command-centre/live")
def live_today(category: str = Query("", max_length=300), group: str = Query("location", pattern=GROUP_PATTERN),
               date_: str | None = Query(None, alias="date"), _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
               settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> dict:
    """Today (or ?date=, any earlier day) from the Pocket HRMS APIs: who is in, who left, on leave / on duty, not punched
    in, late; by group. category: "" = Head Office, Plant and the Pocket-tracked Sales people; "pocket_sales" = only
    those people; "all" = everyone; or a comma-separated list of categories."""
    today = today_ist()
    return live.live_today(db, today, _late_after(db, settings), _scope(db, category), group,
                           settings.jobs.pocket_sync_minutes or None, _day(date_, today))


@router.get("/command-centre/live/people")
def live_people(state: str = Query("", pattern="^(|in_office|left|on_duty|leave|off|not_in)$"), category: str = Query("", max_length=300),
                group: str = Query("", pattern="^(|location|department|manager|category)$"), name: str = Query("", max_length=200),
                late: bool = False, arrived: str = Query("", max_length=20), date_: str | None = Query(None, alias="date"),
                _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), settings: Settings = Depends(get_settings),
                db: Session = Depends(get_db)) -> dict:
    """The people behind a live number (arrived = an arrival bin label from /command-centre/live; date = a past day)."""
    if arrived and arrived not in live.BUCKET_LABELS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown arrival window.")
    today = today_ist()
    out = live.live_people(db, today, _late_after(db, settings), state, _scope(db, category), group, name, late, arrived,
                           _day(date_, today))
    return {**out, "rows": out["rows"][:MAX_ROWS]}


@router.get("/command-centre/people-events")
def people_events(days: int = Query(30, ge=7, le=366), category: str = Query("", max_length=100),
                  _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    """Joiners and leavers of the last `days` (7 to 366, default 30), people serving notice, work anniversaries this week,
    next holidays, headcount and attrition, a 12-month series; `category` narrows to one Pocket HRMS category."""
    return live.people_events(db, today_ist(), days, category.strip(), get_command_centre_settings(db)["pocket_sales_codes"])


@router.get("/command-centre/module-history")
def module_history(module: str = Query(..., pattern="^(ho|sales)$"), from_: str | None = Query(None, alias="from"),
                   to: str | None = None, _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    """Processed days over a range (default the last 30, at most 92): ho = Module 1 (Head Office file), sales = Bizom."""
    today = today_ist()
    end = _day(to, today) or today
    start = _day(from_, today) or end - timedelta(days=29)
    if start > end:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The start day must not be after the end day.")
    if (end - start).days + 1 > cc.MAX_RANGE_DAYS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Choose at most {cc.MAX_RANGE_DAYS} days.")
    return cc.module_history(db, module, start, end)


@router.get("/command-centre/history")
def history(from_: str | None = Query(None, alias="from"), to: str | None = None, category: str = Query("", max_length=300),
            group: str = Query("location", pattern=GROUP_PATTERN), _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
            settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> dict:
    """Pocket HRMS attendance over a range (default the last 30 days, at most 92) against the period before it."""
    today = today_ist()
    end = _day(to, today) or today
    start = _day(from_, today) or end - timedelta(days=29)
    if start > end:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The start day must not be after the end day.")
    if (end - start).days + 1 > live.MAX_HISTORY_DAYS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Choose at most {live.MAX_HISTORY_DAYS} days.")
    return live.history(db, start, end, today, _late_after(db, settings), _scope(db, category), group)


class CommandCentreSettingsIn(BaseModel):
    pocket_sales_codes: list[str] = Field(default_factory=list, max_length=200)


def _with_people(db: Session, codes: list[str]) -> dict:
    found = {live.norm_code(e.code): e for e in db.scalars(select(PocketEmployee))}
    return {"pocket_sales_codes": codes,
            "people": [{"code": c, "name": found[live.norm_code(c)].name if live.norm_code(c) in found else None,
                        "category": found[live.norm_code(c)].category if live.norm_code(c) in found else None,
                        "active": bool(found[live.norm_code(c)].is_active) if live.norm_code(c) in found else False}
                       for c in codes]}


@router.get("/command-centre/settings")
def cc_settings(_: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    """Sales people whose attendance comes from Pocket HRMS punches; they join Head Office and Plant in the live view."""
    return _with_people(db, get_command_centre_settings(db)["pocket_sales_codes"])


@router.put("/command-centre/settings")
def cc_settings_save(body: CommandCentreSettingsIn, principal: Principal = Depends(require(Perm.MANAGE_SETTINGS)),
                     db: Session = Depends(get_db)) -> dict:
    codes = list(dict.fromkeys(c.strip().upper() for c in body.pocket_sales_codes if c.strip()))
    known = {live.norm_code(e.code) for e in db.scalars(select(PocketEmployee))}
    unknown = [c for c in codes if live.norm_code(c) not in known]
    if unknown:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"Not in the Pocket HRMS employee master: {', '.join(unknown)}.")
    save_command_centre_settings(db, {"pocket_sales_codes": codes}, principal.username)
    record_activity(db, "COMMAND_CENTRE_SETTINGS", "SUCCESS", username=principal.username, detail={"pocket_sales_codes": codes})
    return _with_people(db, codes)
