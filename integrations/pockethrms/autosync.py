"""Scheduled Pocket HRMS synchronisation (decision D4, docs/architecture/PLATFORM_ASSESSMENT_AND_PLAN.md).

Runs every 10 minutes from the web app's own background thread (integrations/pockethrms/autoloop.py, started by
`main.py serve`, jobs.pocket_sync_minutes) so it no longer depends on a Windows task; `main.py pocket-sync` (Task
Scheduler) runs the same tick and shares the lock:
  * attendance (yesterday + today) on every run between 07:00 and 22:00 IST;
  * the employee master when the last successful master sync is older than EMPLOYEES_EVERY_MINUTES (30 min);
  * day status (Get Attendance: status, shift, applications) for yesterday + today, with the punches (phase P11);
  * once a day, a catch-up re-fetch of the CATCH_UP_DAYS before yesterday (punches and day status), so a day whose
    last fetch ran before it ended (weekend, stopped server, late leave approval) gets its final data;
  * the holiday calendar of the current year once a day (HOLIDAYS_EVERY_MINUTES);
  * reporting lines (Get Employee Data) with each employee-master run, and the official category / dropdown lists once a
    day (phase P12). Salaries are never fetched by this job (on request only, VIEW_PAYROLL).
One cross-process lock ("pocket_sync", shared with HR's "Sync now" buttons) guarantees two syncs never overlap.
Failures are recorded in pocket_sync_run and picked up by `main.py monitor --alert`.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import select

from core.config import Settings
from core.timeutils import IST, ensure_utc, now_utc
from database.connection import session_scope
from database.models.staff import PocketSyncRun
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.daysync import sync_day_status, sync_holidays
from integrations.pockethrms.mastersync import sync_lookups, sync_reporting_lines
from integrations.pockethrms.sync import sync_attendance, sync_employees

log = logging.getLogger(__name__)

LOCK_NAME = "pocket_sync"
EMPLOYEES_EVERY_MINUTES = 30          # attendance every run (10 min); the employee master and reporting lines every 30 min
ATTENDANCE_HOURS_IST = (7, 22)        # attendance is synced from 07:00 to 21:59 IST
HOLIDAYS_EVERY_MINUTES = 24 * 60      # the holiday calendar changes rarely: once a day
CATCH_UP_DAYS = 7                     # once a day, re-fetch the 7 days before yesterday
CATCH_UP_EVERY_HOURS = 20


def last_success(session, sync_type: str) -> datetime | None:
    run = session.scalar(select(PocketSyncRun).where(PocketSyncRun.sync_type == sync_type, PocketSyncRun.status == "SUCCESS")
                         .order_by(PocketSyncRun.id.desc()))
    return ensure_utc(run.finished_at) if run and run.finished_at else None


def catch_up_due(session, today, now: datetime) -> bool:
    """True when no successful attendance fetch reaching back CATCH_UP_DAYS before yesterday finished in the last
    CATCH_UP_EVERY_HOURS."""
    since = now - timedelta(hours=CATCH_UP_EVERY_HOURS)
    run = session.scalar(select(PocketSyncRun).where(
        PocketSyncRun.sync_type == "ATTENDANCE", PocketSyncRun.status == "SUCCESS",
        PocketSyncRun.target_from <= today - timedelta(days=CATCH_UP_DAYS + 1)).order_by(PocketSyncRun.id.desc()))
    return run is None or run.finished_at is None or ensure_utc(run.finished_at) < since


def run_scheduled(settings: Settings, engine, *, now: datetime | None = None, force_employees: bool = False,
                  force_attendance: bool = False, actor: str = "scheduler") -> dict:
    """One scheduled tick. Returns {"employees": status|"skipped"|..., "attendance": ...}. Raises daily.jobs.JobLocked
    when another sync holds the lock."""
    from daily.jobs import job_lock

    if not AuthenticationManager().is_configured:
        log.warning("pocket hrms sync skipped: POCKET_HRMS_AUTH_TOKEN is not configured")
        return {"employees": "not_configured", "attendance": "not_configured"}
    now = now or now_utc()
    local = now.astimezone(IST)
    out: dict[str, str] = {}
    with job_lock(settings, LOCK_NAME):
        with session_scope(engine) as s:
            last = last_success(s, "EMPLOYEES")
        due = force_employees or last is None or now - last >= timedelta(minutes=EMPLOYEES_EVERY_MINUTES)
        if due:
            out["employees"] = _guarded(engine, lambda s: sync_employees(s, actor=actor).status, "employee master")
            out["reporting_lines"] = _guarded(engine, lambda s: sync_reporting_lines(s, actor).status, "reporting lines")
            out["routing_master"] = _guarded(engine, _map_routing_master, "routing master mapping") \
                if out["employees"] == "SUCCESS" else "skipped (employee sync failed)"
        else:
            out["employees"] = out["reporting_lines"] = out["routing_master"] = "skipped (synced recently)"
        if force_attendance or ATTENDANCE_HOURS_IST[0] <= local.hour < ATTENDANCE_HOURS_IST[1]:
            today = local.date()
            out["attendance"] = _guarded(engine, lambda s: sync_attendance(s, today - timedelta(days=1), today, actor=actor).status,
                                         "attendance")
            out["day_status"] = _guarded(engine, lambda s: sync_day_status(s, today - timedelta(days=1), today, actor=actor).status,
                                         "day status")
            with session_scope(engine) as s:
                due_catch_up = catch_up_due(s, today, now)
            if due_catch_up:
                first, last_day = today - timedelta(days=CATCH_UP_DAYS + 1), today - timedelta(days=2)
                out["catch_up"] = _guarded(engine, lambda s: _catch_up(s, first, last_day, actor), "catch-up")
            else:
                out["catch_up"] = "skipped (done today)"
        else:
            out["attendance"] = out["day_status"] = out["catch_up"] = "skipped (outside 07:00-22:00 IST)"
        with session_scope(engine) as s:
            last_hol = last_success(s, "HOLIDAYS")
        if force_attendance or last_hol is None or now - last_hol >= timedelta(minutes=HOLIDAYS_EVERY_MINUTES):
            out["holidays"] = _guarded(engine, lambda s: sync_holidays(s, local.year, actor=actor).status, "holidays")
        else:
            out["holidays"] = "skipped (synced today)"
        with session_scope(engine) as s:
            last_lk = last_success(s, "LOOKUPS")
        if force_employees or last_lk is None or now - last_lk >= timedelta(minutes=HOLIDAYS_EVERY_MINUTES):
            out["lookups"] = _guarded(engine, lambda s: sync_lookups(s, actor).status, "lookups")
        else:
            out["lookups"] = "skipped (synced today)"
    log.info("pocket hrms scheduled sync", extra=out)
    return out


def _map_routing_master(session) -> str:
    """The Head Office routing master follows Pocket HRMS when HR has switched that on (workforce.ho_automap)."""
    from workforce.ho_automap import run_if_on

    return run_if_on(session)


def _catch_up(session, first, last_day, actor: str) -> str:
    """Punches, then day status, for the catch-up window (the lock is already held)."""
    att = sync_attendance(session, first, last_day, actor=actor)
    if att.status != "SUCCESS":
        return att.status
    return sync_day_status(session, first, last_day, actor=actor).status


def _guarded(engine, work, label: str) -> str:
    """Run one sync in its own transaction. The sync functions record API failures themselves; anything unexpected is
    logged by type only and reported as FAILED (the other part still runs)."""
    try:
        with session_scope(engine) as s:
            return work(s)
    except Exception as exc:  # noqa: BLE001 - boundary of a scheduled job
        log.error("pocket hrms %s sync crashed", label, extra={"error": type(exc).__name__})
        return "FAILED"
