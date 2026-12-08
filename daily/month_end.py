"""Head Office month-end in API mode: the month's Permission Report, then the month-end report, with no manual step after
the upload.

Pocket HRMS gives attendance, day status, leave and on duty through the API, but not short-leave permissions. So:
  * every day at 09:30 the daily job builds yesterday from Pocket HRMS and prepares / sends the daily emails without
    permissions (daily.jobs);
  * on the 1st of the month (about 1 PM) HR uploads the Permission Report of the WHOLE previous month, once. That starts
    run_month_end():
      1. re-fetch the month from Pocket HRMS (final punches, day status and approvals; integrations.pockethrms.refetch);
      2. rebuild every API day of the month from it, each with its stored Permission Report kept;
      3. apply the month's Permission Report to every day it covers (late / left early inside an approved permission
         is excused);
      4. generate the month-end report (daily.monthly), sent as Settings say (approval first, or straight away; test
         recipient when set).
  * the scheduled month-end task (main.py monthly, daily at 10:00) waits for that upload in API mode, and finishes the
    month-end if the run after the upload did not.
Daily emails already sent are never sent again; unsent ones of a changed day are prepared again.
"""

from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.config import Settings
from daily import jobs, mail, service
from daily.analysis import FileError
from daily.settings_store import get_email_settings
from database.connection import session_scope
from database.models.daily import AppSetting, JobRun, MailItem

KEY = "m1_month_permission"          # {month: {"file", "uploaded_by", "uploaded_at", "path", "sha256", "run"}}
LOCK = "month_end"
REFETCH_TRIES, REFETCH_WAIT_S = 10, 30      # the 10-minute sync holds the Pocket HRMS lock for about a minute
SLEEP = time.sleep                          # patched in tests


def _months(s: Session) -> dict:
    row = s.get(AppSetting, KEY)
    return json.loads(row.value) if row else {}


def _save_months(s: Session, value: dict, actor: str) -> None:
    row = s.get(AppSetting, KEY) or AppSetting(key=KEY)
    row.value, row.updated_by = json.dumps(value, default=str), actor
    s.add(row)
    s.flush()


def month_of(dates: set[date]) -> str:
    """The one month a Permission Report covers. Raises FileError for an empty report or one spanning months."""
    months = {d.strftime("%Y-%m") for d in dates}
    if not months:
        raise FileError("The Permission Report has no dated permissions.")
    if len(months) > 1:
        raise FileError("The Permission Report covers more than one month (" + ", ".join(sorted(months)) +
                        "). Export one month: the 1st to the last day.")
    return months.pop()


def permission_status(s: Session, month: str) -> dict | None:
    return _months(s).get(month)


def record_upload(s: Session, settings: Settings, filename: str, data: bytes, actor: str) -> dict:
    """Check the file is a Permission Report of one month, store it and remember it for that month. Nothing is
    recalculated here; run_month_end() does that."""
    from daily.monthly import month_bounds

    inc = service.identify(settings, filename, data)
    if inc.kind != "PERMISSION":
        raise FileError(f"{inc.filename} is a {service.SOURCE_LABEL[inc.kind]}, not a Permission Report.")
    month = month_of(inc.dates)
    if month_bounds(month)[1] >= jobs.today_ist():
        raise FileError(f"{month} has not ended yet. Upload the Permission Report of a finished month (on the 1st or later).")
    inc.report_date = month_bounds(month)[1]              # stored with the month's last day
    path, sha = service._store_file(settings, inc)
    months = _months(s)
    months[month] = {"file": inc.filename, "path": path, "sha256": sha, "uploaded_by": actor, "permissions": len(inc.permission_day.permissions),
                     "dates": len(inc.dates),
                     "uploaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "run": None}
    _save_months(s, months, actor)
    return {"month": month, **{k: v for k, v in months[month].items() if k != "path"}}


def _apply_permission(s: Session, settings: Settings, month: str, actor: str) -> dict:
    """Steps 2 and 3: rebuild every API day of the month (stored permission kept) and apply the month's Permission
    Report to every day it covers."""
    from daily import apimode
    from daily.monthly import month_bounds

    entry = _months(s)[month]
    perm = service._stored(settings, entry["path"], entry["file"])
    if perm is None:
        raise FileError(f"The stored Permission Report of {month} is missing; upload it again.")
    cfg = get_email_settings(s, settings)
    first, last = month_bounds(month)
    out = {"rebuilt": 0, "permission_days": 0, "no_attendance": [], "emails_prepared_again": []}
    d = first
    while d <= last:
        up = service.current_upload(s, d)
        if up is None:
            out["no_attendance"].append(d.isoformat())
        else:
            if up.data_source == apimode.API:
                up, _ = apimode.build_day(s, settings, d, actor, plan_emails=False, require_on=False)
                out["rebuilt"] += 1
            if d in perm.dates:
                up = service.process_files(s, settings, [(entry["file"], perm.data)], actor, replace=True,
                                           kinds=["PERMISSION"], day=d)
                out["permission_days"] += 1
            waiting = s.scalar(select(MailItem.id).where(MailItem.report_date == d, ~MailItem.recipient_key.like("MONTHLY:%"),
                                                         MailItem.status.in_(mail.sendable_statuses(cfg))).limit(1))
            if waiting is not None:
                mail.build_plan(s, settings, up, actor)
                out["emails_prepared_again"].append(d.isoformat())
        d += timedelta(days=1)
    return out


def run_month_end(settings: Settings, engine, month: str, actor: str = "scheduler", trigger: str = "SCHEDULED") -> dict:
    """Steps 1 to 4 for one month whose Permission Report is uploaded. Recorded as job MONTH_END (Automation screen);
    an unattended failure is alerted. Raises jobs.JobLocked while another month-end runs."""
    from daily import apimode, monthly
    from integrations.pockethrms.refetch import refetch

    with jobs.job_lock(settings, LOCK):
        with session_scope(engine) as s:
            run_id = jobs.start_job(s, "MONTH_END", month, trigger, actor).id
        summary: dict = {"month": month}
        try:
            with session_scope(engine) as s:
                if permission_status(s, month) is None:
                    raise FileError(f"No Permission Report uploaded for {month}.")
                if apimode.is_on(s):
                    first, last = monthly.month_bounds(month)
                    for _ in range(REFETCH_TRIES):
                        summary["refetch"] = refetch(s, settings, first, last, actor)["status"]
                        if summary["refetch"] != "BUSY":
                            break
                        SLEEP(REFETCH_WAIT_S)
            with session_scope(engine) as s:
                summary["days"] = _apply_permission(s, settings, month, actor)
            result = monthly.generate(settings, engine, month, None, trigger=trigger, actor=actor)
            summary["monthly"] = {k: result.get(k) for k in ("status", "days", "employees", "attendance_pct", "emails", "problem")}
            status = jobs.SUCCESS if result.get("status") == jobs.SUCCESS else jobs.PARTIAL
            with session_scope(engine) as s:
                jobs.finish_job(s, s.get(JobRun, run_id), status, summary, result.get("problem"))
                months = _months(s)
                months[month]["run"] = {"status": status, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                        "emails": result.get("emails")}
                _save_months(s, months, actor)
            return {"run_id": run_id, "status": status, **summary}
        except Exception as exc:  # recorded and alerted, then re-raised
            with session_scope(engine) as s:
                jobs.finish_job(s, s.get(JobRun, run_id), jobs.FAILED, summary, f"{type(exc).__name__}: {exc}")
                months = _months(s)
                if month in months:
                    months[month]["run"] = {"status": jobs.FAILED, "error": str(exc)[:300],
                                            "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
                    _save_months(s, months, actor)
                jobs.alert(s, settings, f"Month-end {month}: failed", f"{type(exc).__name__}: {exc}")
            raise


def scheduled(settings: Settings, engine, month: str, actor: str = "scheduler") -> dict:
    """The scheduled month-end task in API mode: wait for the month's Permission Report; once it is in, finish the
    month-end unless the run after the upload already did."""
    with session_scope(engine) as s:
        entry = permission_status(s, month)
    if entry is None:
        return {"status": "WAITING", "month": month,
                "note": f"Waiting for the Permission Report of {month} (Upload page, on the 1st at about 1 PM)."}
    if (entry.get("run") or {}).get("status") == jobs.SUCCESS:
        return {"status": "DONE", "month": month, "note": f"Month-end {month} already done after the Permission Report upload."}
    return run_month_end(settings, engine, month, actor)
