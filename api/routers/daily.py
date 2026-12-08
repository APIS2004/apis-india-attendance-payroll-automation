"""Upload a day, see its insights, download/preview the reports, (re)send emails."""

from __future__ import annotations

import json
from datetime import date

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.deps import get_db, get_engine, get_settings, require
from core.config import Settings
from daily import employees as emp
from daily import mail, routing, service
from daily.settings_store import get_email_settings
from security.audit import record_activity
from security.authorization import has_permission
from daily.analysis import FileError
from daily.render import file_stem
from database.models.daily import DayUpload, EmailLog
from security.permissions import Perm, Principal

router = APIRouter(tags=["daily"])

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _day(db: Session, report_date: date) -> DayUpload:
    up = service.current_upload(db, report_date)
    if up is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No upload for that date.")
    return up


def _day_payload(db: Session, up: DayUpload, include_rows: bool = True) -> dict:
    insights = json.loads(up.insights)
    # every upload of this date (a day re-analysed later, e.g. with an On Duty Report, keeps its sent emails)
    emails = [{"scope": e.scope, "recipients": e.recipients, "status": e.status, "mode": e.mode, "error": e.error,
               "sent_at": e.sent_at.isoformat(), "sent_by": e.sent_by}
              for e in db.scalars(select(EmailLog).join(DayUpload, DayUpload.upload_id == EmailLog.upload_id)
                                  .where(DayUpload.report_date == up.report_date).order_by(EmailLog.id))]
    out = {"upload_id": up.upload_id, "report_date": up.report_date.isoformat(), "file": up.original_filename,
           "permission_file": up.permission_filename, "onduty_file": up.onduty_filename,
           "uploaded_by": up.uploaded_by, "uploaded_at": up.uploaded_at.isoformat(), "employees": up.employees,
           "insights": insights, "emails": emails}
    if include_rows:
        out["rows"] = service.rows_for(db, up.upload_id)
    return out


@router.get("/upload/options")
def upload_options(principal: Principal = Depends(require(Perm.UPLOAD_AND_SEND)), settings: Settings = Depends(get_settings),
                   db: Session = Depends(get_db)) -> dict:
    """Defaults for the Upload screen."""
    cfg = get_email_settings(db, settings)
    return {"default_mode": service.default_send_mode(cfg), "wait_for_permission": cfg.wait_for_permission, "mode": cfg.mode,
            "test_recipient": cfg.test_recipient, "test_cc": cfg.test_cc,
            "can_import_master": has_permission(principal, Perm.MANAGE_EMPLOYEES), "employees": len(emp.list_all(db))}


def _import_master(db: Session, settings: Settings, principal: Principal, name: str, data: bytes) -> dict:
    if not has_permission(principal, Perm.MANAGE_EMPLOYEES):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You are not allowed to import the employee master.")
    try:
        rows = emp.read_master_file(name, data)
    except emp.EmployeeError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Employee master: {exc}") from None
    result = emp.import_rows(db, rows, principal.username).as_dict()
    try:
        extras = emp.read_routing_extras(name, data)
    except emp.EmployeeError:
        extras = {}
    if extras:
        result["routing"] = routing.apply_workbook(db, settings, extras, principal.username)
    record_activity(db, "EMPLOYEE_IMPORT", "SUCCESS", username=principal.username,
                    detail={k: v for k, v in result.items() if k not in ("problems", "routing")})
    return result


@router.post("/days/upload")
async def upload(master: UploadFile | None = File(None), hrms: UploadFile | None = File(None), permission: UploadFile | None = File(None),
                 onduty: UploadFile | None = File(None),
                 files: list[UploadFile] | None = File(None), file: UploadFile | None = File(None),
                 replace: bool = Form(False), send_mode: str = Form(""),
                 principal: Principal = Depends(require(Perm.UPLOAD_AND_SEND)), settings: Settings = Depends(get_settings),
                 db: Session = Depends(get_db)) -> dict:
    """Up to four datasets at once: the employee master (optional, imported first so routing uses it), and the
    Pocket HRMS Attendance Summary, Permission Report and On Duty Report of one day.
    send_mode: 'auto' = send the emails right away, 'manual' = wait on Approve emails, '' = Settings default."""
    if send_mode not in ("", service.AUTO, service.MANUAL):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "send_mode must be 'auto' or 'manual'.")
    limit = settings.uploads.max_file_size_mb * 1024 * 1024 + 1
    slotted = [(f, kind) for f, kind in ((hrms, "HRMS"), (permission, "PERMISSION"), (onduty, "ONDUTY")) if f is not None]
    generic = [(f, None) for f in (files or []) + ([file] if file else []) if f is not None]
    chosen = slotted + generic
    if master is None and not chosen:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose a file to upload.")
    if len(chosen) > 3:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            "Upload at most three files: the Attendance Summary, the Permission Report and the On Duty Report.")
    master_result = None
    if master is not None:
        master_result = _import_master(db, settings, principal, master.filename or "employees.xlsx", await master.read(limit))
        if not chosen:
            return {"master_import": master_result, "report_date": None, "mail": [], "auto_sent": False,
                    "send_note": "Employee master updated. Upload the attendance files to prepare the emails."}
    payload = [(f.filename or "upload.xlsx", await f.read(limit)) for f, _ in chosen]
    if [k for _, k in chosen] == ["ONDUTY"]:
        try:
            inc = service.identify(settings, payload[0][0], payload[0][1])
        except FileError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
        if inc.kind == "ONDUTY" and len(inc.dates) > 1:
            res = service.apply_onduty_report(db, settings, payload[0][0], payload[0][1], principal.username)
            note = (f"On Duty Report ({res['requests']} requests, {res['dates']} dates): {len(res['updated'])} day(s) updated, "
                    f"{len(res['unchanged'])} already up to date"
                    + (f", {len(res['no_attendance'])} without an Attendance Summary (upload those days first)" if res["no_attendance"] else "")
                    + ". No emails were sent" + (f"; the waiting emails of {', '.join(res['emails_prepared_again'])} were prepared again"
                                                 if res["emails_prepared_again"] else "") + ".")
            return {"report_date": None, "mail": [], "auto_sent": False, "master_import": master_result, "send_note": note,
                    "onduty_history": res}
    try:
        up, items, note = service.upload_files_and_send(db, settings, payload, principal.username, replace,
                                                         send_mode or None, [k for _, k in chosen])
    except FileError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    except service.AlreadyUploaded as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    cfg = get_email_settings(db, settings)
    sendable = mail.sendable_statuses(cfg)
    return {**_day_payload(db, up, include_rows=False), "send_note": note, "mail": [mail.item_dict(i, sendable) for i in items],
            "auto_sent": any(i.status in mail.DELIVERED for i in items), "master_import": master_result,
            "send_mode": send_mode or service.default_send_mode(cfg)}


# ---------------------------------------------------------------- month-end Permission Report (API mode)
def _month_end_in_background(settings: Settings, engine, month: str, actor: str) -> None:
    from daily import jobs, month_end

    try:
        month_end.run_month_end(settings, engine, month, actor=actor, trigger="UPLOAD")
    except jobs.JobLocked:
        pass                          # another month-end is running; the scheduled task finishes it
    except Exception:  # noqa: BLE001 - recorded as a failed job run and alerted inside run_month_end
        pass


@router.get("/days/permission-month")
def permission_month_status(_: Principal = Depends(require(Perm.VIEW_INSIGHTS)), settings: Settings = Depends(get_settings),
                            db: Session = Depends(get_db)) -> dict:
    """Months whose Permission Report is in, the month-end run after each, the month due now, and how emails go out."""
    from daily import apimode, month_end, monthly

    cfg = get_email_settings(db, settings)
    months = {m: {k: v for k, v in e.items() if k != "path"} for m, e in sorted(month_end._months(db).items(), reverse=True)}
    return {"api_mode": apimode.is_on(db), "due": monthly.previous_month(), "months": months,
            "email": {"mode": cfg.mode, "approval_required": cfg.approval_required, "auto_send": cfg.auto_send,
                      "test_recipient": cfg.test_recipient or None}}


@router.post("/days/permission-month", status_code=status.HTTP_202_ACCEPTED)
async def permission_month_upload(background: BackgroundTasks, file: UploadFile = File(...),
                                  principal: Principal = Depends(require(Perm.UPLOAD_AND_SEND)),
                                  settings: Settings = Depends(get_settings), engine=Depends(get_engine),
                                  db: Session = Depends(get_db)) -> dict:
    """The Permission Report of a whole finished month (on the 1st, about 1 PM). Stored now; then, in the background:
    re-fetch the month from Pocket HRMS, apply the permissions to every day, and generate the month-end report
    (sent as Settings say). Progress: Automation (job MONTH_END) and GET /days/permission-month."""
    from daily import month_end

    limit = settings.uploads.max_file_size_mb * 1024 * 1024 + 1
    data = await file.read(limit)
    try:
        out = month_end.record_upload(db, settings, file.filename or "PermissionReport.xlsx", data, principal.username)
    except FileError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    record_activity(db, "PERMISSION_MONTH_UPLOAD", "SUCCESS", username=principal.username,
                    detail={"month": out["month"], "dates": out["dates"], "permissions": out["permissions"]})
    db.commit()                       # the background run reads it in its own session
    background.add_task(_month_end_in_background, settings, engine, out["month"], principal.username)
    return {**out, "started": True,
            "note": f"Permission Report for {out['month']} saved. The month-end is running now: re-fetch from Pocket HRMS, "
                    "permissions applied to every day, then the month-end report. Follow it on Automation."}


@router.get("/days")
def days(_: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> list[dict]:
    out = []
    for up in db.scalars(select(DayUpload).where(DayUpload.is_current.is_(True)).order_by(DayUpload.report_date.desc()).limit(400)):
        s = json.loads(up.insights)["scopes"]["ALL"]["summary"]
        sent = db.scalars(select(EmailLog.status).join(DayUpload, DayUpload.upload_id == EmailLog.upload_id)
                          .where(DayUpload.report_date == up.report_date)).all()
        out.append({"report_date": up.report_date.isoformat(), "employees": up.employees, "attendance_pct": s["attendance_pct"],
                    "has_hrms": bool(up.stored_path), "has_permission": bool(up.permission_path), "has_onduty": bool(up.onduty_path),
                    "absent": s["counts"]["ABSENT"], "late": s["late"], "emails": len(sent),
                    "email_failed": sum(1 for x in sent if x == "FAILED"), "uploaded_at": up.uploaded_at.isoformat()})
    return out


@router.get("/days/{report_date}")
def day(report_date: date, _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    return _day_payload(db, _day(db, report_date))


def _scope(up: DayUpload, scope: str) -> str:
    try:
        return service.check_scope(up, scope)
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None


@router.get("/days/{report_date}/pack")
def day_pack(report_date: date, scope: str = Query("ALL"), _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
             settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> dict:
    """The last 30 report days for the people in this scope: trend, weekday heatmap, per-person strips and (for 'All
    employees') one row per HOD's team. Same counting as the daily numbers; off days are left out of every %."""
    from daily import pack30
    from daily.settings_store import get_rules

    up = _day(db, report_date)
    scope = _scope(up, scope)
    rows = service.rows_for(db, up.upload_id)
    if scope.startswith("HOD:"):
        rows = [r for r in rows if r["hod"] == scope[4:]]
    elif scope != "ALL":
        rows = [r for r in rows if r["category"] == scope]
    group = {r["code"].upper(): r["hod"] or "No HOD assigned" for r in rows} if scope == "ALL" and any(r["hod"] for r in rows) else None
    return pack30.pack(db, up.report_date, {r["code"].upper() for r in rows}, group, get_rules(db, settings).single_punch_counts_present)


@router.get("/days/{report_date}/reconciliation")
def day_reconciliation(report_date: date, fmt: str = Query("json", alias="format", pattern="^(json|csv)$"),
                       _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> Response:
    """The stored day checked against Pocket HRMS: identity (employee master) and punches (attendance API). Read-only:
    it never changes the day's statuses, counts or emails (decision D2)."""
    from daily import reconcile

    rec = reconcile.reconcile_day(db, _day(db, report_date))
    if fmt == "csv":
        from core.safecsv import to_csv
        return Response(to_csv(reconcile.CSV_HEAD, reconcile.csv_rows(rec)), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="attendance_reconciliation_{report_date.isoformat()}.csv"'})
    from fastapi.responses import JSONResponse
    return JSONResponse(rec)


@router.get("/days/{report_date}/excel")
def excel(report_date: date, scope: str = Query("ALL"), _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
          settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> Response:
    up = _day(db, report_date)
    scope = _scope(up, scope)
    content = service.excel_bytes(settings, up, scope, service.rows_for(db, up.upload_id))
    return Response(content, media_type=XLSX,
                    headers={"Content-Disposition": f'attachment; filename="{file_stem(up.report_date, scope)}.xlsx"'})


@router.get("/days/{report_date}/dashboard")
def dashboard(report_date: date, scope: str = Query("ALL"), _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
              settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> Response:
    up = _day(db, report_date)
    scope = _scope(up, scope)
    content = service.dashboard_bytes(settings, up, scope, service.rows_for(db, up.upload_id), db)
    return Response(content, media_type="text/html; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{file_stem(up.report_date, scope)}_dashboard.html"',
        # Self-contained page: its own inline script/styles only, no network access.
        "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; sandbox allow-scripts"})


@router.post("/days/{report_date}/recalculate")
def recalculate(report_date: date, principal: Principal = Depends(require(Perm.UPLOAD_AND_SEND)),
                settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> dict:
    try:
        up = service.recalculate(db, settings, report_date, principal.username)
    except service.StoredFilesGone as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from None
    return _day_payload(db, up, include_rows=False)


@router.get("/emails")
def emails(_: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.execute(select(EmailLog, DayUpload.report_date).join(DayUpload, DayUpload.upload_id == EmailLog.upload_id)
                      .order_by(EmailLog.id.desc()).limit(500)).all()
    return [{"id": e.id, "report_date": d.isoformat(), "scope": e.scope, "recipients": e.recipients, "subject": e.subject,
             "mode": e.mode, "status": e.status, "error": e.error, "sent_by": e.sent_by, "sent_at": e.sent_at.isoformat()}
            for e, d in rows]


# ---------------------------------------------------------------- permissions typed in by HR (no Pocket HRMS permission API)
class PermissionRow(BaseModel):
    employee_code: str
    start: str
    end: str
    status: str = "APPROVED"


class PermissionsIn(BaseModel):
    entries: list[PermissionRow] = []
    complete: bool = False


@router.get("/days/{report_date}/permissions")
def get_permissions(report_date: date, _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    from daily import permission_entries as pe

    up = service.current_upload(db, report_date)
    return {"date": report_date.isoformat(), "entries": [pe.as_dict(r) for r in pe.entries(db, report_date)],
            "complete": pe.is_complete(db, report_date), "day_uploaded": up is not None,
            "permission_file": up.permission_filename if up else None}


@router.put("/days/{report_date}/permissions")
def put_permissions(report_date: date, body: PermissionsIn, principal: Principal = Depends(require(Perm.UPLOAD_AND_SEND)),
                    settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> dict:
    """Save the day's permissions. If the day's attendance is in, it is recounted with them, and its emails are prepared
    to WAIT on Approve emails (never sent from here)."""
    from daily import permission_entries as pe

    try:
        saved = pe.save(db, report_date, [r.model_dump() for r in body.entries], body.complete, principal.username)
    except pe.EntryError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    note = "Saved. The attendance of this day is not in yet; the permissions are applied when it is."
    mail_count = 0
    if service.current_upload(db, report_date) is not None:
        try:
            up = service.recalculate(db, settings, report_date, principal.username)
        except service.StoredFilesGone as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None
        except FileError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
        items, waiting = service.plan_and_maybe_send(db, settings, up, principal.username, service.MANUAL)
        mail_count = len(items)
        note = ("Saved and applied: the day was recounted with these permissions. "
                + (waiting or f"{mail_count} email(s) are waiting on Approve emails."))
    return {**saved, "note": note, "emails_waiting": mail_count}
