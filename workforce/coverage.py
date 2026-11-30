"""API coverage: for every input the attendance modules need, what Pocket HRMS (or another API) delivers right now and
what is still manual or missing. Read-only; computed from what the syncs stored, so it is as live as the last sync.

Each row:
    key, area, need, replaces (the manual input it can replace), source, status, have / of / pct, last_sync, note
status:
    API      delivered by an API, with good coverage in the last sync
    PARTIAL  delivered by an API, but the last sync failed, is old, or covers too few people
    MANUAL   no API provides it today: a file upload or HR's own entry
    MISSING  needed but nobody provides it yet

`readiness()` answers one question for HR: can Head Office / Plant switch to API mode "On" (no daily file uploads)?
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.timeutils import today_ist
from daily import apimode
from database.models.daily import DayUpload, Employee, PermissionDayStatus
from database.models.sales import SalesDayUpload, SalesEmployee
from database.models.staff import (PocketAttendance, PocketDayStatus, PocketEmployee, PocketHoliday,
                                   PocketReportingLine, PocketSyncRun)

GOOD_PCT = 95.0                     # coverage at or above this counts as fully delivered
STALE = {"EMPLOYEES": timedelta(hours=3), "ATTENDANCE": timedelta(hours=2), "DAY_STATUS": timedelta(hours=2),
         "REPORTING_LINES": timedelta(hours=3), "HOLIDAYS": timedelta(days=2), "LOOKUPS": timedelta(days=2)}
HO_CATEGORIES = ("head office", "plant")


def _last_run(s: Session, sync_type: str) -> PocketSyncRun | None:
    return s.scalar(select(PocketSyncRun).where(PocketSyncRun.sync_type == sync_type, PocketSyncRun.status != "RUNNING")
                    .order_by(PocketSyncRun.started_at.desc()).limit(1))


def _sync(s: Session, sync_type: str, now: datetime) -> dict:
    run = _last_run(s, sync_type)
    if not run:
        return {"type": sync_type, "status": "NEVER", "at": None, "stale": True, "error": None}
    at = run.finished_at or run.started_at
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return {"type": sync_type, "status": run.status, "at": at.isoformat(),
            "stale": now - at > STALE.get(sync_type, timedelta(days=1)), "error": run.error_kind}


def _pct(have: int, of: int) -> float | None:
    return round(100 * have / of, 1) if of else None


def _row(key, area, need, replaces, source, *, have=None, of=None, sync=None, manual=False, missing=False, note=""):
    pct = _pct(have, of) if have is not None and of is not None else None
    if missing:
        status = "MISSING"
    elif manual:
        status = "MANUAL"
    elif sync and (sync["status"] != "SUCCESS" or sync["stale"]):
        status = "PARTIAL"
    elif pct is not None and pct < GOOD_PCT:
        status = "PARTIAL"
    else:
        status = "API"
    return {"key": key, "area": area, "need": need, "replaces": replaces, "source": source, "status": status,
            "have": have, "of": of, "pct": pct, "last_sync": sync, "note": note}


def _ho_codes(s: Session, cfg: dict) -> set[str]:
    cats = {c.strip().lower() for c in (cfg.get("categories") or [])} or set(HO_CATEGORIES)
    return {c.upper() for (c,) in s.execute(select(PocketEmployee.code).where(
        PocketEmployee.is_active.is_(True), func.lower(PocketEmployee.category).in_(cats)))}


def coverage(s: Session, *, today: date | None = None, now: datetime | None = None) -> dict:
    today = today or today_ist()
    now = now or datetime.now(timezone.utc)
    cfg = apimode.get_config(s)
    ho = _ho_codes(s, cfg)
    active = s.scalar(select(func.count()).select_from(PocketEmployee).where(PocketEmployee.is_active.is_(True))) or 0
    rows = []

    # --- Head Office / Plant daily attendance (replaces the Attendance Summary and On Duty uploads)
    ds_day = s.scalar(select(func.max(PocketDayStatus.attendance_date)).where(PocketDayStatus.attendance_date < today))
    ds_codes = {c.upper() for (c,) in s.execute(select(PocketDayStatus.employee_code)
                                                .where(PocketDayStatus.attendance_date == ds_day))} if ds_day else set()
    rows.append(_row("ho_day_status", "HO/Plant attendance", "Day status, planned shift and punches per person",
                     "Attendance Summary upload", "Pocket HRMS · Get Attendance",
                     have=len(ds_codes & ho), of=len(ho), sync=_sync(s, "DAY_STATUS", now),
                     note=f"Last day synced: {ds_day:%d-%b-%Y}" if ds_day else "No day synced yet"))
    p_day = s.scalar(select(func.max(PocketAttendance.attendance_date)).where(PocketAttendance.attendance_date < today))
    p_codes = {c.upper() for (c,) in s.execute(select(PocketAttendance.employee_code)
                                               .where(PocketAttendance.attendance_date == p_day))} if p_day else set()
    rows.append(_row("ho_punches", "HO/Plant attendance", "In / out punches and hours", "Attendance Summary upload (times)",
                     "Pocket HRMS · Attendance", have=len(p_codes & ho), of=len(ho), sync=_sync(s, "ATTENDANCE", now),
                     note=f"Last day synced: {p_day:%d-%b-%Y}" if p_day else "No day synced yet"))
    week = today - timedelta(days=7)
    apps = s.execute(select(PocketDayStatus.apply_type, PocketDayStatus.apply_status, func.count())
                     .where(PocketDayStatus.attendance_date >= week, PocketDayStatus.apply_type.is_not(None))
                     .group_by(PocketDayStatus.apply_type, PocketDayStatus.apply_status)).all()
    approved = sum(n for t, st, n in apps if st == apimode.APPROVED)
    unmapped = apimode.unmapped_values(s, cfg)
    n_unmapped = len(unmapped["status"]) + len(unmapped["apply_type"])
    rows.append(_row("ho_applications", "HO/Plant attendance", "On duty, leave and work-from-home applications",
                     "On Duty Report upload", "Pocket HRMS · Get Attendance (applications)",
                     sync=_sync(s, "DAY_STATUS", now),
                     note=f"{approved} approved application(s) in the last 7 days. "
                          + (f"{n_unmapped} Pocket HRMS value(s) still need HR's mapping in API mode settings."
                             if n_unmapped else "Every value seen is mapped.")))
    file_days = {d for (d,) in s.execute(select(DayUpload.report_date).where(
        DayUpload.is_current.is_(True), DayUpload.report_date >= week, DayUpload.permission_path.is_not(None)))}
    typed_days = {d for (d,) in s.execute(select(PermissionDayStatus.report_date).where(
        PermissionDayStatus.complete.is_(True), PermissionDayStatus.report_date >= week))}
    perm_days = len(file_days | typed_days)
    rows.append(_row("ho_permissions", "HO/Plant attendance", "Permissions (late-coming / early-going time windows)",
                     "Permission Report upload", "None - not in any Pocket HRMS API", manual=True,
                     note=f"Typed in or uploaded by HR: permissions complete on {perm_days} of the last 7 days "
                          f"({len(typed_days)} typed in). "
                          "Ask Pocket HRMS for a permissions endpoint."))

    # --- People and organisation
    filled = {f: s.scalar(select(func.count()).select_from(PocketEmployee).where(
        PocketEmployee.is_active.is_(True), col.is_not(None), col != "")) or 0
        for f, col in (("department", PocketEmployee.department), ("designation", PocketEmployee.designation),
                       ("category", PocketEmployee.category), ("location", PocketEmployee.location),
                       ("HOD", PocketEmployee.hod_name), ("work email", PocketEmployee.work_email))}
    gaps = ", ".join(f"{f} {_pct(n, active)}%" for f, n in filled.items() if active and _pct(n, active) < GOOD_PCT)
    rows.append(_row("people", "People", "Who works here: code, name, department, designation, category, location, status, dates",
                     "Employee lists in the routing workbook and the sales staff list", "Pocket HRMS · Employee master",
                     have=active, of=active, sync=_sync(s, "EMPLOYEES", now),
                     note=("Filled for active staff: " + gaps) if gaps else "All key fields filled for active staff."))
    rl = {c.upper(): (mc, mn) for c, mc, mn in s.execute(select(PocketReportingLine.employee_code, PocketReportingLine.manager_code,
                                                                PocketReportingLine.manager_name))}
    act_codes = {c.upper() for (c,) in s.execute(select(PocketEmployee.code).where(PocketEmployee.is_active.is_(True)))}
    with_mgr = sum(1 for c in act_codes if (rl.get(c) or (None, None))[0] or (rl.get(c) or (None, None))[1])
    rows.append(_row("reporting_manager", "Routing", "Reporting manager of each person", "Reporting manager column (manual)",
                     "Pocket HRMS · Employee master (POCKETREPORTINGMANAGER)", have=with_mgr, of=len(act_codes),
                     sync=_sync(s, "REPORTING_LINES", now)))
    emails = {c.upper(): e for c, e in s.execute(select(PocketEmployee.code, PocketEmployee.work_email)
                                                 .where(PocketEmployee.work_email.is_not(None), PocketEmployee.work_email != ""))}
    derivable = sum(1 for c in act_codes if (rl.get(c) or (None, None))[0] and emails.get((rl[c][0] or "").upper()))
    rows.append(_row("manager_email", "Routing", "Manager's email (who gets the person in their daily email)",
                     "Team-lead / manager email columns (manual)", "Worked out: reporting manager → manager's work email",
                     have=derivable, of=len(act_codes), sync=_sync(s, "REPORTING_LINES", now),
                     note="Suggested to HR, who confirms or overrides; never applied without review."))
    ho_master = s.scalar(select(func.count()).select_from(Employee).where(Employee.status == "ACTIVE")) or 0
    hod_mail = s.scalar(select(func.count()).select_from(Employee).where(
        Employee.status == "ACTIVE", Employee.hod_email.is_not(None), Employee.hod_email != "")) or 0
    rows.append(_row("hod_email", "Routing", "HOD email, team-lead email (Sub split ID)", "HO routing workbook",
                     "None - Pocket HRMS returns 'not configured for this company'", have=hod_mail, of=ho_master,
                     manual=True, note="Kept in the HO routing master; HR fills or corrects it there."))
    hol = s.scalar(select(func.count()).select_from(PocketHoliday).where(PocketHoliday.year == today.year,
                                                                         PocketHoliday.missing_since.is_(None))) or 0
    rows.append(_row("holidays", "Calendar", "Company holidays by location", "HR's yearly holiday PDF",
                     "Pocket HRMS · Get Holidays", have=hol, of=hol, sync=_sync(s, "HOLIDAYS", now),
                     note=f"{hol} holiday(s) for {today.year}."))

    # --- Field Sales
    last_b = s.scalar(select(SalesDayUpload).where(SalesDayUpload.is_current.is_(True))
                      .order_by(SalesDayUpload.report_date.desc()).limit(1))
    files = [f for f in ((last_b.attendance_file, last_b.eod_file, last_b.calls_file) if last_b else ()) if f]
    rows.append(_row("bizom", "Field Sales attendance", "Bizom 20447 attendance, 4218 attendance & EOD, 6472 call variance",
                     "Bizom report uploads", "None - no Bizom API connected", manual=True,
                     note=(f"Last day uploaded: {last_b.report_date:%d-%b-%Y}, {len(files)} of 3 reports."
                           if last_b else "No Bizom day uploaded yet.") + " Needs Bizom API access to automate."))
    sales_active = {c.upper() for (c,) in s.execute(select(PocketEmployee.code).where(
        PocketEmployee.is_active.is_(True), func.lower(PocketEmployee.category) == "sales"))}
    listed = {c.upper() for (c,) in s.execute(select(SalesEmployee.code).where(SalesEmployee.status == "ACTIVE"))}
    rows.append(_row("sales_people", "Field Sales", "Who the field sales staff are", "Sales staff list (manual)",
                     "Pocket HRMS · Employee master (category Sales)", have=len(sales_active & listed) if listed else len(sales_active),
                     of=len(listed) if listed else len(sales_active), sync=_sync(s, "EMPLOYEES", now),
                     note=f"{len(sales_active)} active in Pocket HRMS; {len(listed - sales_active)} on the staff list are not."))
    sales_mail = s.scalar(select(func.count()).select_from(SalesEmployee).where(
        SalesEmployee.status == "ACTIVE", SalesEmployee.manager_email.is_not(None), SalesEmployee.manager_email != "")) or 0
    rows.append(_row("sales_routing", "Field Sales", "Manager / ASM / zonal / HOD emails", "Sales staff list (manual)",
                     "Partly worked out from the reporting manager; the rest manual", have=sales_mail, of=len(listed),
                     manual=True, note="Manager emails filled on the sales staff list."))

    summary = {k: sum(1 for r in rows if r["status"] == k) for k in ("API", "PARTIAL", "MANUAL", "MISSING")}
    return {"generated_at": now.isoformat(), "rows": rows, "summary": summary, "readiness": readiness(s, rows, cfg)}


def readiness(s: Session, rows: list[dict], cfg: dict) -> dict:
    """Can HO/Plant run without the daily Attendance Summary and On Duty uploads? Lists what still blocks it."""
    by = {r["key"]: r for r in rows}
    blockers = []
    if by["ho_day_status"]["status"] != "API":
        blockers.append("Day status from Pocket HRMS is not complete or not current (see the first row).")
    unmapped = apimode.unmapped_values(s, cfg)
    if unmapped["status"] or unmapped["apply_type"]:
        blockers.append(f"{len(unmapped['status']) + len(unmapped['apply_type'])} Pocket HRMS value(s) are not mapped "
                        "(API mode settings).")
    if cfg.get("mode") == "off":
        blockers.append("Run a parallel comparison on 2-4 uploaded days first (mode: Parallel run → Compare).")
    return {"mode": cfg.get("mode", "off"), "ready": not blockers, "blockers": blockers,
            "still_manual": ["Permissions (no Pocket HRMS API)", "HOD / team-lead emails (not in Pocket HRMS)",
                             "Bizom reports (no Bizom API connected)"]}
