"""Synchronisation for the Pocket HRMS endpoints added in phase P11: day status (GetAttendance) and holidays (GetHolidays).

Same rules as the employee and punch syncs (integrations/pockethrms/sync.py): every run is logged in pocket_sync_run, a
failed call changes nothing, unchanged rows are not rewritten, and a changed row keeps its old values in pocket_change.
Nothing here changes a Module 1 status, count, recipient or email: the day check (daily/reconcile.py) only compares.
"""

from __future__ import annotations

import json
import logging
from datetime import date

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from core.timeutils import now_utc, today_ist
from database.models.staff import PocketDayStatus, PocketEmployee, PocketHoliday, PocketSyncRun
from integrations.pockethrms.client import PocketHRMSClient
from integrations.pockethrms.daystatus import DayStatusRecord
from integrations.pockethrms.errors import PocketHRMSError
from ingestion.landing import land_sync
from integrations.pockethrms.sync import SyncOutcome, _change, _diff

log = logging.getLogger("integrations.pockethrms.daysync")

DAY_FIELDS = (
    "status", "planned_shift", "shift_time", "shift_start", "shift_end", "in_time", "out_time", "total_working_hrs",
    "reporting_manager_code", "reporting_manager_name", "apply_type", "apply_date", "apply_status", "accepted_date",
    "accepted_manager_code", "accepted_manager_name", "total_working_days",
)


def _start(session: Session, sync_type: str, actor: str, d_from: date | None = None, d_to: date | None = None) -> PocketSyncRun:
    run = PocketSyncRun(sync_type=sync_type, target_from=d_from, target_to=d_to, status="RUNNING", triggered_by=actor,
                        started_at=now_utc())
    session.add(run)
    session.flush()
    return run


def _failed(session: Session, run: PocketSyncRun, exc: Exception) -> SyncOutcome:
    run.status = "FAILED"
    run.error_kind = exc.kind if isinstance(exc, PocketHRMSError) else "INVALID_REQUEST"
    run.error_message = str(exc)[:500]
    run.finished_at = now_utc()
    session.flush()
    land_sync(session, run.sync_type, run.triggered_by, None, run.id, status="FAILED", detail={"error_kind": run.error_kind})
    log.warning("pockethrms %s sync failed", run.sync_type.lower(), extra={"kind": run.error_kind})
    return SyncOutcome(run_id=run.id, sync_type=run.sync_type, status="FAILED", records_fetched=0, records_inserted=0,
                       records_updated=0, records_unchanged=0, duplicates_skipped=0, partial_skipped=0, unmatched_count=0,
                       error_kind=run.error_kind, error_message=run.error_message)


def _finish(session: Session, run: PocketSyncRun, *, fetched: int, inserted: int, updated: int, unchanged: int,
            duplicates: int = 0, partial: int = 0, unmatched: int = 0, details: dict | None = None) -> SyncOutcome:
    run.status = "SUCCESS"
    run.records_fetched, run.records_inserted, run.records_updated, run.records_unchanged = fetched, inserted, updated, unchanged
    run.duplicates_skipped, run.partial_skipped, run.unmatched_count = duplicates, partial, unmatched
    run.details = json.dumps(details) if details else None
    run.finished_at = now_utc()
    session.flush()
    return SyncOutcome(run_id=run.id, sync_type=run.sync_type, status="SUCCESS", records_fetched=fetched,
                       records_inserted=inserted, records_updated=updated, records_unchanged=unchanged,
                       duplicates_skipped=duplicates, partial_skipped=partial, unmatched_count=unmatched)


def _apply(row: PocketDayStatus, rec: DayStatusRecord, matched: bool, ts) -> None:
    for f in DAY_FIELDS:
        setattr(row, f, getattr(rec, f))
    row.is_matched = matched
    row.synced_at = ts


def sync_day_status(session: Session, from_date: date, to_date: date, actor: str, *, employee_code: str | None = None,
                    client: PocketHRMSClient | None = None) -> SyncOutcome:
    """Fetch GetAttendance for [from_date, to_date] and upsert; other dates are never touched."""
    client = client or PocketHRMSClient()
    run = _start(session, "DAY_STATUS", actor, from_date, to_date)
    try:
        batch = client.day_status.fetch(from_date, to_date, employee_code=employee_code)
    except (PocketHRMSError, ValueError) as exc:
        return _failed(session, run, exc)
    land_sync(session, "DAY_STATUS", actor, ((f"{r.employee_code}|{r.attendance_date}", r) for r in batch.records), run.id,
              detail={"from": from_date, "to": to_date, "filtered": bool(employee_code)})

    known = set(session.scalars(select(PocketEmployee.code)))
    cond = [PocketDayStatus.attendance_date >= from_date, PocketDayStatus.attendance_date <= to_date]
    if employee_code:
        cond.append(PocketDayStatus.employee_code == employee_code.strip().upper())
    existing = {(r.employee_code, r.attendance_date): r for r in session.scalars(select(PocketDayStatus).where(and_(*cond)))}
    ts = now_utc()
    inserted = updated = unchanged = unmatched = 0
    for rec in batch.records:
        matched = rec.employee_code in known
        unmatched += not matched
        cur = existing.get((rec.employee_code, rec.attendance_date))
        if cur is None:
            row = PocketDayStatus(employee_code=rec.employee_code, attendance_date=rec.attendance_date)
            _apply(row, rec, matched, ts)
            session.add(row)
            existing[(rec.employee_code, rec.attendance_date)] = row
            inserted += 1
            continue
        changes = _diff(cur, rec, DAY_FIELDS)
        if cur.is_matched != matched:
            changes["is_matched"] = [cur.is_matched, matched]
        if changes:
            _apply(cur, rec, matched, ts)
            _change(session, "DAY_STATUS", rec.employee_code, "UPDATED", run.id, changes, day=rec.attendance_date, ts=ts)
            updated += 1
        else:
            unchanged += 1
    details = {"free_text_remarks_dropped": batch.free_text_remarks} if batch.free_text_remarks else None
    out = _finish(session, run, fetched=batch.total_raw, inserted=inserted, updated=updated, unchanged=unchanged,
                  duplicates=batch.duplicates_skipped, partial=batch.partial_skipped, unmatched=unmatched, details=details)
    log.info("pockethrms day status sync succeeded", extra={"fetched": batch.total_raw, "inserted": inserted, "updated": updated})
    return out


def sync_holidays(session: Session, year: int | None, actor: str, *, client: PocketHRMSClient | None = None) -> SyncOutcome:
    """Fetch GetHolidays for a year (all locations). A holiday no longer returned keeps its row with missing_since set."""
    client = client or PocketHRMSClient()
    year = year or today_ist().year
    run = _start(session, "HOLIDAYS", actor, date(year, 1, 1), date(year, 12, 31))
    try:
        records, received, skipped = client.holidays.fetch(year)
    except (PocketHRMSError, ValueError) as exc:
        return _failed(session, run, exc)
    if received and not records:
        return _failed(session, run, PocketHRMSError("Get Holidays API: no row had a holiday date; nothing changed.",
                                                     kind="INVALID_RESPONSE"))
    land_sync(session, "HOLIDAYS", actor, ((f"{r.location}|{r.holiday_date}", r) for r in records), run.id,
              detail={"year": year})
    existing = {(h.location, h.holiday_date): h for h in session.scalars(select(PocketHoliday).where(PocketHoliday.year == year))}
    ts, today = now_utc(), today_ist()
    inserted = updated = unchanged = 0
    seen = set()
    for rec in records:
        if rec.holiday_date.year != year:
            skipped += 1
            continue
        key = (rec.location, rec.holiday_date)
        seen.add(key)
        cur = existing.get(key)
        if cur is None:
            session.add(PocketHoliday(year=year, location=rec.location, holiday_date=rec.holiday_date, name=rec.name,
                                      is_optional=rec.is_optional, synced_at=ts))
            inserted += 1
        elif (cur.name, cur.is_optional, cur.missing_since) != (rec.name, rec.is_optional, None):
            cur.name, cur.is_optional, cur.missing_since, cur.synced_at = rec.name, rec.is_optional, None, ts
            updated += 1
        else:
            unchanged += 1
    missing = 0
    if records:                       # an empty answer never marks the whole year missing
        for key, h in existing.items():
            if key not in seen and h.missing_since is None:
                h.missing_since = today
                missing += 1
    return _finish(session, run, fetched=received, inserted=inserted, updated=updated, unchanged=unchanged, partial=skipped,
                   details={"no_longer_returned": missing} if missing else None)
