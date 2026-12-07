"""Controlled synchronization and query services for Pocket HRMS Staff & Employee Management."""

from __future__ import annotations

import json
import logging
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import and_, delete, desc, select
from sqlalchemy.orm import Session

from core.timeutils import now_utc, punch_timestamps, today_ist
from ingestion.landing import land_sync
from database.models.daily import DayUpload, Employee as RoutingEmployee, EmployeeDay
from database.models.staff import PocketAttendance, PocketChange, PocketEmployee, PocketSyncRun
from integrations.pockethrms.client import PocketHRMSClient
from integrations.pockethrms.errors import PocketHRMSError
from integrations.pockethrms.validator import AttendanceRecord, EmployeeRecord

log = logging.getLogger("integrations.pockethrms.sync")

_ATT_FIELDS = (
    "employee_name",
    "designation",
    "grade",
    "in_time",
    "out_time",
    "in_raw",
    "out_raw",
    "early_time",
    "late_time",
    "total_working_hrs",
    "ot_hours",
    "normal_working_hours",
    "normal_working_hours_woho",
    "punch_state",
    "is_matched",
)


# Employee fields compared and kept in the change history (what _apply_employee_fields writes).
_EMP_FIELDS = (
    "name", "first_name", "middle_name", "last_name", "company", "category", "department", "designation", "grade",
    "branch", "location", "city", "state", "cost_centre", "hod_name", "emp_status", "is_active", "date_of_joining",
    "confirmation_date", "resignation_date", "last_working_date", "work_email",
)
PARTIAL_RESPONSE_SHARE = 0.5      # a master response with fewer than half the known employees is treated as partial
PARTIAL_RESPONSE_MIN_KNOWN = 20   # ... once at least this many employees are known
RUN_LOG_KEEP_DAYS = 30


def _plain(value: Any) -> Any:
    return value.isoformat() if isinstance(value, date) else value


def _diff(row: Any, rec: Any, fields: tuple[str, ...]) -> dict[str, list]:
    """{field: [old, new]} for every field whose value differs (dates as ISO strings)."""
    out = {}
    for f in fields:
        old, new = getattr(row, f), getattr(rec, f)
        if old != new:
            out[f] = [_plain(old), _plain(new)]
    return out


def _change(session: Session, entity: str, code: str, action: str, run_id: int, changes: dict | None = None,
            day: date | None = None, ts=None) -> None:
    session.add(PocketChange(entity=entity, employee_code=code, day=day, action=action,
                             changes=json.dumps(changes, ensure_ascii=False) if changes else None, run_id=run_id,
                             occurred_at=ts or now_utc()))


def prune_run_log(session: Session, keep_days: int = RUN_LOG_KEEP_DAYS) -> int:
    """Delete sync-run log rows older than keep_days (the change history itself is kept)."""
    cutoff = now_utc() - timedelta(days=keep_days)
    return session.execute(delete(PocketSyncRun).where(PocketSyncRun.started_at < cutoff,
                                                       PocketSyncRun.status != "RUNNING")).rowcount or 0


@dataclass(frozen=True)
class SyncOutcome:
    run_id: int
    sync_type: str
    status: str
    records_fetched: int
    records_inserted: int
    records_updated: int
    records_unchanged: int
    duplicates_skipped: int
    partial_skipped: int
    unmatched_count: int
    error_kind: str | None = None
    error_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "sync_type": self.sync_type,
            "status": self.status,
            "records_fetched": self.records_fetched,
            "records_inserted": self.records_inserted,
            "records_updated": self.records_updated,
            "records_unchanged": self.records_unchanged,
            "duplicates_skipped": self.duplicates_skipped,
            "partial_skipped": self.partial_skipped,
            "unmatched_count": self.unmatched_count,
            "error_kind": self.error_kind,
            "error_message": self.error_message,
        }


def _apply_employee_fields(row: PocketEmployee, rec: EmployeeRecord, ts) -> None:
    row.name = rec.name
    row.first_name = rec.first_name
    row.middle_name = rec.middle_name
    row.last_name = rec.last_name
    row.company = rec.company
    row.category = rec.category
    row.department = rec.department
    row.designation = rec.designation
    row.grade = rec.grade
    row.branch = rec.branch
    row.location = rec.location
    row.city = rec.city
    row.state = rec.state
    row.cost_centre = rec.cost_centre
    row.hod_name = rec.hod_name
    row.emp_status = rec.emp_status
    row.is_active = rec.is_active
    row.date_of_joining = rec.date_of_joining
    row.confirmation_date = rec.confirmation_date
    row.resignation_date = rec.resignation_date
    row.last_working_date = rec.last_working_date
    row.work_email = rec.work_email
    row.raw_hash = rec.raw_hash
    row.synced_at = ts


def sync_employees(
    session: Session,
    actor: str,
    *,
    client: PocketHRMSClient | None = None,
) -> SyncOutcome:
    """Fetch Employee Master from Pocket HRMS and upsert into pocket_employee atomically."""
    client = client or PocketHRMSClient()
    started = now_utc()
    run = PocketSyncRun(
        sync_type="EMPLOYEES",
        status="RUNNING",
        triggered_by=actor,
        started_at=started,
    )
    session.add(run)
    session.flush()

    try:
        batch = client.employees.fetch_all()
    except PocketHRMSError as exc:
        run.status = "FAILED"
        run.error_kind = exc.kind
        run.error_message = str(exc)[:500]
        run.finished_at = now_utc()
        session.flush()
        land_sync(session, "EMPLOYEES", actor, None, run.id, status="FAILED", detail={"error_kind": exc.kind})
        log.warning("pockethrms employee sync failed", extra={"kind": exc.kind, "actor": actor})
        return SyncOutcome(
            run_id=run.id,
            sync_type=run.sync_type,
            status=run.status,
            records_fetched=0,
            records_inserted=0,
            records_updated=0,
            records_unchanged=0,
            duplicates_skipped=0,
            partial_skipped=0,
            unmatched_count=0,
            error_kind=run.error_kind,
            error_message=run.error_message,
        )

    land_sync(session, "EMPLOYEES", actor, ((r.code, r) for r in batch.records), run.id)
    existing = {e.code: e for e in session.scalars(select(PocketEmployee))}
    ts = now_utc()
    inserted = updated = unchanged = 0
    new_codes: set[str] = set()

    known_before = sum(1 for e in existing.values() if e.missing_since is None)
    returned = 0
    for rec in batch.records:
        cur = existing.get(rec.code)
        if cur is None:
            row = PocketEmployee(code=rec.code, name=rec.name, emp_status=rec.emp_status, raw_hash=rec.raw_hash, synced_at=ts, created_at=ts, updated_at=ts)
            _apply_employee_fields(row, rec, ts)
            session.add(row)
            existing[rec.code] = row
            new_codes.add(rec.code)
            inserted += 1
            _change(session, "EMPLOYEE", rec.code, "NEW", run.id, ts=ts)
        elif cur.raw_hash != rec.raw_hash:
            changes = _diff(cur, rec, _EMP_FIELDS)
            _apply_employee_fields(cur, rec, ts)
            cur.updated_at = ts
            updated += 1
            if changes:
                _change(session, "EMPLOYEE", rec.code, "UPDATED", run.id, changes, ts=ts)
        else:
            unchanged += 1               # unchanged rows are not written (no churn every sync)
        if cur is not None and cur.missing_since is not None:
            _change(session, "EMPLOYEE", rec.code, "RETURNED", run.id, {"missing_since": [cur.missing_since.isoformat(), None]}, ts=ts)
            cur.missing_since = None
            returned += 1

    # Employees Pocket HRMS no longer returns are marked, never deleted - unless the response looks partial.
    seen = {r.code for r in batch.records}
    details: dict[str, Any] = {"duplicate_codes": list(batch.duplicate_codes), "returned": returned}
    if known_before >= PARTIAL_RESPONSE_MIN_KNOWN and len(seen) < PARTIAL_RESPONSE_SHARE * known_before:
        details["warning"] = (f"Pocket HRMS returned {len(seen)} employees, fewer than half of the {known_before} known; "
                              "treated as a partial response - nobody was marked missing.")
        log.warning("pockethrms employee response looks partial", extra={"returned": len(seen), "known": known_before})
    else:
        newly_missing = 0
        today = today_ist()
        for code, emp in existing.items():
            if code not in seen and emp.missing_since is None:
                emp.missing_since = today
                newly_missing += 1
                _change(session, "EMPLOYEE", code, "MISSING", run.id, ts=ts)
        details["newly_missing"] = newly_missing

    # Reconcile previously unmatched attendance rows if their employee codes just arrived.
    if new_codes:
        for att in session.scalars(select(PocketAttendance).where(PocketAttendance.is_matched.is_(False))):
            if att.employee_code in existing:
                att.is_matched = True

    run.status = "SUCCESS"
    run.records_fetched = batch.total_raw
    run.records_inserted = inserted
    run.records_updated = updated
    run.records_unchanged = unchanged
    run.duplicates_skipped = batch.duplicates_skipped
    run.partial_skipped = batch.partial_skipped
    run.details = json.dumps(details)
    run.finished_at = now_utc()
    prune_run_log(session)
    session.flush()
    log.info(
        "pockethrms employee sync succeeded",
        extra={"fetched": batch.total_raw, "inserted": inserted, "updated": updated, "unchanged": unchanged},
    )
    return SyncOutcome(
        run_id=run.id,
        sync_type=run.sync_type,
        status=run.status,
        records_fetched=run.records_fetched,
        records_inserted=inserted,
        records_updated=updated,
        records_unchanged=unchanged,
        duplicates_skipped=batch.duplicates_skipped,
        partial_skipped=batch.partial_skipped,
        unmatched_count=0,
    )


def _attendance_changed(row: PocketAttendance, rec: AttendanceRecord, matched: bool) -> bool:
    for field in _ATT_FIELDS:
        if field == "is_matched":
            if row.is_matched != matched:
                return True
        elif getattr(row, field) != getattr(rec, field):
            return True
    return False


def _apply_attendance_fields(row: PocketAttendance, rec: AttendanceRecord, matched: bool, ts) -> None:
    for field in _ATT_FIELDS:
        if field == "is_matched":
            row.is_matched = matched
        else:
            setattr(row, field, getattr(rec, field))
    row.in_at, row.out_at = punch_timestamps(rec.attendance_date, rec.in_time, rec.out_time)
    row.synced_at = ts


def sync_attendance(
    session: Session,
    from_date: date,
    to_date: date,
    actor: str,
    *,
    employee_code: str | None = None,
    client: PocketHRMSClient | None = None,
) -> SyncOutcome:
    """Fetch attendance telemetry for [from_date, to_date] and upsert without overwriting other dates."""
    client = client or PocketHRMSClient()
    started = now_utc()
    run = PocketSyncRun(
        sync_type="ATTENDANCE",
        target_from=from_date,
        target_to=to_date,
        status="RUNNING",
        triggered_by=actor,
        started_at=started,
    )
    session.add(run)
    session.flush()

    try:
        batch = client.attendance.fetch(from_date, to_date, employee_code=employee_code)
    except (PocketHRMSError, ValueError) as exc:
        run.status = "FAILED"
        run.error_kind = exc.kind if isinstance(exc, PocketHRMSError) else "INVALID_REQUEST"
        run.error_message = str(exc)[:500]
        run.finished_at = now_utc()
        session.flush()
        land_sync(session, "ATTENDANCE", actor, None, run.id, status="FAILED", detail={"error_kind": run.error_kind})
        log.warning("pockethrms attendance sync failed", extra={"kind": run.error_kind, "actor": actor})
        return SyncOutcome(
            run_id=run.id,
            sync_type=run.sync_type,
            status=run.status,
            records_fetched=0,
            records_inserted=0,
            records_updated=0,
            records_unchanged=0,
            duplicates_skipped=0,
            partial_skipped=0,
            unmatched_count=0,
            error_kind=run.error_kind,
            error_message=run.error_message,
        )

    land_sync(session, "ATTENDANCE", actor, ((f"{r.employee_code}|{r.attendance_date}", r) for r in batch.records), run.id,
              detail={"from": from_date, "to": to_date, "filtered": bool(employee_code)})
    known_codes = set(session.scalars(select(PocketEmployee.code)))
    conditions = [
        PocketAttendance.attendance_date >= from_date,
        PocketAttendance.attendance_date <= to_date,
    ]
    if employee_code:
        conditions.append(PocketAttendance.employee_code == employee_code.strip().upper())
    existing = {
        (row.employee_code, row.attendance_date): row
        for row in session.scalars(select(PocketAttendance).where(and_(*conditions)))
    }

    ts = now_utc()
    inserted = updated = unchanged = unmatched = 0
    for rec in batch.records:
        matched = rec.employee_code in known_codes
        if not matched:
            unmatched += 1
        key = (rec.employee_code, rec.attendance_date)
        cur = existing.get(key)
        if cur is None:
            row = PocketAttendance(
                employee_code=rec.employee_code,
                attendance_date=rec.attendance_date,
                punch_state=rec.punch_state,
                is_matched=matched,
                synced_at=ts,
            )
            _apply_attendance_fields(row, rec, matched, ts)
            session.add(row)
            existing[key] = row
            inserted += 1
        elif _attendance_changed(cur, rec, matched):
            changes = _diff(cur, rec, tuple(f for f in _ATT_FIELDS if f != "is_matched"))
            if cur.is_matched != matched:
                changes["is_matched"] = [cur.is_matched, matched]
            _apply_attendance_fields(cur, rec, matched, ts)
            updated += 1
            _change(session, "ATTENDANCE", rec.employee_code, "UPDATED", run.id, changes, day=rec.attendance_date, ts=ts)
        else:
            unchanged += 1               # unchanged rows are not written

    run.status = "SUCCESS"
    run.records_fetched = batch.total_raw
    run.records_inserted = inserted
    run.records_updated = updated
    run.records_unchanged = unchanged
    run.duplicates_skipped = batch.duplicates_skipped
    run.partial_skipped = batch.partial_skipped
    run.unmatched_count = unmatched
    run.finished_at = now_utc()
    session.flush()
    log.info(
        "pockethrms attendance sync succeeded",
        extra={"fetched": batch.total_raw, "inserted": inserted, "updated": updated, "unmatched": unmatched},
    )
    return SyncOutcome(
        run_id=run.id,
        sync_type=run.sync_type,
        status=run.status,
        records_fetched=run.records_fetched,
        records_inserted=inserted,
        records_updated=updated,
        records_unchanged=unchanged,
        duplicates_skipped=batch.duplicates_skipped,
        partial_skipped=batch.partial_skipped,
        unmatched_count=unmatched,
    )


def _canonical_hod_label(raw: str | None) -> str:
    if not raw:
        return "Unassigned"
    return raw.strip()


def _group_breakdown(
    rows: list[PocketEmployee],
    getter,
    *,
    case_fold: bool = False,
) -> list[dict[str, Any]]:
    buckets: dict[str, dict[str, Any]] = {}
    for emp in rows:
        raw = getter(emp)
        label = raw.strip() if raw and raw.strip() else "Unassigned"
        key = label.lower() if case_fold else label
        if key not in buckets:
            # Prefer mixed-case display label over ALL-CAPS when folding
            buckets[key] = {"name": label, "total": 0, "active": 0, "inactive": 0}
        elif case_fold and buckets[key]["name"].isupper() and not label.isupper():
            buckets[key]["name"] = label
        b = buckets[key]
        b["total"] += 1
        if emp.is_active:
            b["active"] += 1
        else:
            b["inactive"] += 1
    return sorted(buckets.values(), key=lambda x: (-x["active"], -x["total"], x["name"]))


def get_sync_status(session: Session, *, token_configured: bool, limit: int = 10) -> dict[str, Any]:
    runs = list(session.scalars(select(PocketSyncRun).order_by(desc(PocketSyncRun.id)).limit(limit)))
    last_emp_ok = session.scalar(
        select(PocketSyncRun)
        .where(PocketSyncRun.sync_type == "EMPLOYEES", PocketSyncRun.status == "SUCCESS")
        .order_by(desc(PocketSyncRun.id))
        .limit(1)
    )
    last_att_ok = session.scalar(
        select(PocketSyncRun)
        .where(PocketSyncRun.sync_type == "ATTENDANCE", PocketSyncRun.status == "SUCCESS")
        .order_by(desc(PocketSyncRun.id))
        .limit(1)
    )
    return {
        "token_configured": token_configured,
        "last_employee_sync_at": last_emp_ok.finished_at.isoformat() if last_emp_ok and last_emp_ok.finished_at else None,
        "last_attendance_sync_at": last_att_ok.finished_at.isoformat() if last_att_ok and last_att_ok.finished_at else None,
        "recent_runs": [
            {
                "id": r.id,
                "sync_type": r.sync_type,
                "target_from": r.target_from.isoformat() if r.target_from else None,
                "target_to": r.target_to.isoformat() if r.target_to else None,
                "status": r.status,
                "records_fetched": r.records_fetched,
                "records_inserted": r.records_inserted,
                "records_updated": r.records_updated,
                "records_unchanged": r.records_unchanged,
                "duplicates_skipped": r.duplicates_skipped,
                "partial_skipped": r.partial_skipped,
                "unmatched_count": r.unmatched_count,
                "error_kind": r.error_kind,
                "error_message": r.error_message,
                "triggered_by": r.triggered_by,
                "started_at": r.started_at.isoformat(),
                "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            }
            for r in runs
        ],
    }


def _routing_managers_by_code(session: Session) -> dict[str, str]:
    rows = session.execute(select(RoutingEmployee.code, RoutingEmployee.reporting_manager)).all()
    return {c.upper(): rm for c, rm in rows if rm}


POCKET_MASTER_RM, POCKET_RM, ROUTING_RM = "pocket_hrms_master", "pocket_hrms", "local_routing_master"


def _pocket_managers_by_code(session: Session, days: int = 45) -> dict[str, str]:
    """Reporting manager from Pocket HRMS Get Attendance (phase P11): the latest day-status record of each person within
    the last `days` days that names one."""
    from database.models.staff import PocketDayStatus

    since = today_ist() - timedelta(days=days)
    rows = session.execute(select(PocketDayStatus.employee_code, PocketDayStatus.reporting_manager_name, PocketDayStatus.reporting_manager_code)
                           .where(PocketDayStatus.attendance_date >= since, PocketDayStatus.reporting_manager_name.is_not(None))
                           .order_by(PocketDayStatus.attendance_date)).all()
    return {c.upper(): f"{n} ({rc})" if rc else n for c, n, rc in rows}


def _managers(session: Session) -> tuple[dict[str, str], dict[str, str]]:
    """(code -> reporting manager, code -> source): the Pocket HRMS employee master (P12), then Pocket HRMS day status
    (P11), then the Module 1 routing master."""
    from database.models.staff import PocketReportingLine

    master = {c: (f"{n} ({mc})" if mc and n and n != mc else n or mc) for c, n, mc in session.execute(
        select(PocketReportingLine.employee_code, PocketReportingLine.manager_name, PocketReportingLine.manager_code)) if n or mc}
    pocket, routing = _pocket_managers_by_code(session), _routing_managers_by_code(session)
    names = {**routing, **pocket, **master}
    return names, {c: POCKET_MASTER_RM if c in master else POCKET_RM if c in pocket else ROUTING_RM for c in names}


def _routing_hods_by_code(session: Session) -> dict[str, str]:
    """HOD from the Module 1 routing master (local routing metadata - never written into the Pocket HRMS record)."""
    rows = session.execute(select(RoutingEmployee.code, RoutingEmployee.hod_name)).all()
    return {c.upper(): h for c, h in rows if h}


def _employee_to_dict(emp: PocketEmployee, routing_managers: dict[str, str], routing_hods: dict[str, str] | None = None,
                      rm_sources: dict[str, str] | None = None) -> dict[str, Any]:
    return {
        "code": emp.code,
        "name": emp.name,
        "department": emp.department,
        "designation": emp.designation,
        "grade": emp.grade,
        "category": emp.category,
        "company": emp.company,
        "branch": emp.branch,
        "location": emp.location,
        "city": emp.city,
        "state": emp.state,
        "cost_centre": emp.cost_centre,
        "hod_name": emp.hod_name,
        "routing_hod": (routing_hods or {}).get(emp.code),           # Module 1 routing master, shown with its source
        "reporting_manager": routing_managers.get(emp.code),
        "reporting_manager_source": (rm_sources or {}).get(emp.code),
        "emp_status": emp.emp_status,
        "is_active": emp.is_active,
        "date_of_joining": emp.date_of_joining.isoformat() if emp.date_of_joining else None,
        "last_working_date": emp.last_working_date.isoformat() if emp.last_working_date else None,
        "synced_at": emp.synced_at.isoformat(),
    }


def get_dashboard_and_directory(
    session: Session,
    *,
    q: str = "",
    department: str = "",
    designation: str = "",
    hod: str = "",
    location: str = "",
    status: str = "ACTIVE",
    category: str = "",
    sort_by: str = "code",
    sort_dir: str = "asc",
    page: int = 1,
    page_size: int = 50,
    token_configured: bool = False,
) -> dict[str, Any]:
    all_rows = list(session.scalars(select(PocketEmployee).order_by(PocketEmployee.code)))
    routing_managers, rm_sources = _managers(session)

    total = len(all_rows)
    active = sum(1 for e in all_rows if e.is_active)
    inactive = total - active

    # Scope breakdowns to active employees when status == "ACTIVE" or return both total & active per bucket.
    kpis = {
        "total_employees": total,
        "active_employees": active,
        "inactive_employees": inactive,
        "by_status": [
            {"name": k, "count": v}
            for k, v in sorted(Counter(e.emp_status for e in all_rows).items(), key=lambda x: (-x[1], x[0]))
        ],
        "by_department": _group_breakdown(all_rows, lambda e: e.department),
        "by_location": _group_breakdown(all_rows, lambda e: e.location),
        "by_hod": _group_breakdown(all_rows, lambda e: e.hod_name, case_fold=True),
        "by_designation": _group_breakdown(all_rows, lambda e: e.designation),
    }

    facets = {
        "departments": sorted({e.department for e in all_rows if e.department}),
        "designations": sorted({e.designation for e in all_rows if e.designation}),
        "hods": sorted(
            {b["name"] for b in kpis["by_hod"] if b["name"] != "Unassigned"}
        ),
        "locations": sorted({e.location for e in all_rows if e.location}),
        "categories": sorted({e.category for e in all_rows if e.category}),
        "statuses": sorted({e.emp_status for e in all_rows if e.emp_status}),
    }

    needle = q.strip().lower()
    st_filter = status.strip()
    filtered: list[PocketEmployee] = []
    for e in all_rows:
        if st_filter.upper() == "ACTIVE" and not e.is_active:
            continue
        if st_filter.upper() == "INACTIVE" and e.is_active:
            continue
        if st_filter.upper() not in ("", "ALL", "ACTIVE", "INACTIVE") and e.emp_status.lower() != st_filter.lower():
            continue
        if department and (e.department or "") != department:
            continue
        if designation and (e.designation or "") != designation:
            continue
        if hod and (e.hod_name or "").strip().lower() != hod.strip().lower():
            continue
        if location and (e.location or "") != location:
            continue
        if category and (e.category or "") != category:
            continue
        if needle:
            rm = routing_managers.get(e.code, "")
            hay = " ".join(
                str(x or "")
                for x in (e.code, e.name, e.department, e.designation, e.hod_name, rm, e.location, e.emp_status)
            ).lower()
            if needle not in hay:
                continue
        filtered.append(e)

    sort_key_map = {
        "code": lambda e: e.code,
        "name": lambda e: (e.name or "").lower(),
        "department": lambda e: (e.department or "").lower(),
        "designation": lambda e: (e.designation or "").lower(),
        "hod_name": lambda e: (e.hod_name or "").lower(),
        "reporting_manager": lambda e: (routing_managers.get(e.code) or "").lower(),
        "location": lambda e: (e.location or "").lower(),
        "emp_status": lambda e: (0 if e.is_active else 1, e.emp_status.lower()),
        "date_of_joining": lambda e: e.date_of_joining.isoformat() if e.date_of_joining else "",
    }
    key_fn = sort_key_map.get(sort_by, sort_key_map["code"])
    filtered.sort(key=key_fn, reverse=(sort_dir.lower() == "desc"))

    page_size = max(1, min(page_size, 500))
    total_filtered = len(filtered)
    total_pages = max(1, (total_filtered + page_size - 1) // page_size)
    page = max(1, min(page, total_pages))
    start = (page - 1) * page_size
    routing_hods = _routing_hods_by_code(session)
    items = [_employee_to_dict(e, routing_managers, routing_hods, rm_sources) for e in filtered[start : start + page_size]]

    return {
        "kpis": kpis,
        "facets": facets,
        "employees": items,
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total": total_filtered,
            "total_pages": total_pages,
        },
        "sync": get_sync_status(session, token_configured=token_configured, limit=5),
    }


def _attendance_row_dict(att: PocketAttendance, emp: PocketEmployee | None = None, hr_status: str | None = None) -> dict[str, Any]:
    return {
        "employee_code": att.employee_code,
        "employee_name": emp.name if emp else att.employee_name,
        "department": emp.department if emp else None,
        "designation": att.designation or (emp.designation if emp else None),
        "grade": att.grade or (emp.grade if emp else None),
        "location": emp.location if emp else None,
        "hod_name": emp.hod_name if emp else None,
        "attendance_date": att.attendance_date.isoformat(),
        "in_time": att.in_time,
        "out_time": att.out_time,
        "in_raw": att.in_raw,
        "out_raw": att.out_raw,
        "early_time": att.early_time,
        "late_time": att.late_time,
        "total_working_hrs": att.total_working_hrs,
        "ot_hours": att.ot_hours,
        "normal_working_hours": att.normal_working_hours,
        "normal_working_hours_woho": att.normal_working_hours_woho,
        "punch_state": att.punch_state,
        "is_matched": att.is_matched,
        "hr_status": hr_status,
        "synced_at": att.synced_at.isoformat(),
    }


def _local_hr_statuses(session: Session, from_date: date, to_date: date, employee_code: str | None = None) -> dict[tuple[str, date], str]:
    """Read-only lookup of existing HR-uploaded attendance labels (never modifies daily module)."""
    q = (
        select(EmployeeDay.employee_code, DayUpload.report_date, EmployeeDay.status)
        .join(DayUpload, DayUpload.upload_id == EmployeeDay.upload_id)
        .where(
            DayUpload.is_current.is_(True),
            DayUpload.report_date >= from_date,
            DayUpload.report_date <= to_date,
        )
    )
    if employee_code:
        q = q.where(EmployeeDay.employee_code == employee_code.strip().upper())
    return {(code.upper(), dt): st for code, dt, st in session.execute(q).all()}


def get_employee_profile(
    session: Session,
    code: str,
    *,
    from_date: date,
    to_date: date,
) -> dict[str, Any]:
    norm = code.strip().upper()
    emp = session.scalar(select(PocketEmployee).where(PocketEmployee.code == norm))
    if emp is None:
        raise LookupError(f"Employee {norm!r} not found in Pocket HRMS directory.")

    routing_managers, rm_sources = _managers(session)
    rm = routing_managers.get(emp.code)
    att_rows = list(
        session.scalars(
            select(PocketAttendance)
            .where(
                PocketAttendance.employee_code == norm,
                PocketAttendance.attendance_date >= from_date,
                PocketAttendance.attendance_date <= to_date,
            )
            .order_by(desc(PocketAttendance.attendance_date))
        )
    )
    hr_statuses = _local_hr_statuses(session, from_date, to_date, employee_code=norm)
    recorded_dates = {r.attendance_date for r in att_rows}
    missing_dates: list[str] = []
    cur_d = from_date
    while cur_d <= to_date:
        if cur_d not in recorded_dates:
            missing_dates.append(cur_d.isoformat())
        cur_d += timedelta(days=1)

    punched = sum(1 for r in att_rows if r.punch_state == "PUNCHED")
    single_punch = sum(1 for r in att_rows if r.punch_state.startswith("SINGLE_PUNCH"))
    no_punch = sum(1 for r in att_rows if r.punch_state == "NO_PUNCH")

    return {
        "employee_info": {
            "code": emp.code,
            "name": emp.name,
            "first_name": emp.first_name,
            "middle_name": emp.middle_name,
            "last_name": emp.last_name,
        },
        "employment_info": {
            "emp_status": emp.emp_status,
            "is_active": emp.is_active,
            "date_of_joining": emp.date_of_joining.isoformat() if emp.date_of_joining else None,
            "confirmation_date": emp.confirmation_date.isoformat() if emp.confirmation_date else None,
            "resignation_date": emp.resignation_date.isoformat() if emp.resignation_date else None,
            "last_working_date": emp.last_working_date.isoformat() if emp.last_working_date else None,
            "grade": emp.grade,
            "category": emp.category,
            "work_email": emp.work_email,
            "synced_at": emp.synced_at.isoformat(),
        },
        "organizational_info": {
            "company": emp.company,
            "department": emp.department,
            "designation": emp.designation,
            "branch": emp.branch,
            "location": emp.location,
            "city": emp.city,
            "state": emp.state,
            "cost_centre": emp.cost_centre,
        },
        "reporting_structure": {
            "hod_name": emp.hod_name,
            "reporting_manager": rm,
            "reporting_manager_source": rm_sources.get(emp.code) if rm else None,
        },
        "day_status": _latest_day_status(session, norm),
        "attendance_overview": {
            "from_date": from_date.isoformat(),
            "to_date": to_date.isoformat(),
            "summary": {
                "days_recorded": len(att_rows),
                "punched_days": punched,
                "single_punch_days": single_punch,
                "no_punch_days": no_punch,
                "missing_days": len(missing_dates),
            },
            "missing_dates": missing_dates,
            "records": [
                _attendance_row_dict(r, emp, hr_statuses.get((r.employee_code, r.attendance_date)))
                for r in att_rows
            ],
        },
    }


def _latest_day_status(session: Session, code: str) -> dict[str, Any] | None:
    """The person's latest Pocket HRMS day status (Get Attendance), shown on the profile as Pocket HRMS reports it."""
    from database.models.staff import PocketDayStatus

    d = session.scalar(select(PocketDayStatus).where(PocketDayStatus.employee_code == code)
                       .order_by(desc(PocketDayStatus.attendance_date)).limit(1))
    if d is None:
        return None
    return {"date": d.attendance_date.isoformat(), "status": d.status, "planned_shift": d.planned_shift, "shift_time": d.shift_time,
            "in_time": d.in_time, "out_time": d.out_time, "total_working_hrs": d.total_working_hrs, "apply_type": d.apply_type,
            "apply_status": d.apply_status, "accepted_manager": d.accepted_manager_name,
            "accepted_date": d.accepted_date.isoformat() if d.accepted_date else None, "synced_at": d.synced_at.isoformat()}


def get_attendance_overview(
    session: Session,
    *,
    from_date: date,
    to_date: date,
    q: str = "",
    department: str = "",
    location: str = "",
    punch_state: str = "",
) -> dict[str, Any]:
    emp_by_code = {e.code: e for e in session.scalars(select(PocketEmployee))}
    att_rows = list(
        session.scalars(
            select(PocketAttendance)
            .where(
                PocketAttendance.attendance_date >= from_date,
                PocketAttendance.attendance_date <= to_date,
            )
            .order_by(desc(PocketAttendance.attendance_date), PocketAttendance.employee_code)
        )
    )
    hr_statuses = _local_hr_statuses(session, from_date, to_date)

    needle = q.strip().lower()
    records: list[dict[str, Any]] = []
    unmatched_records: list[dict[str, Any]] = []
    codes_with_attendance: set[str] = set()

    for att in att_rows:
        emp = emp_by_code.get(att.employee_code)
        if emp is not None:
            codes_with_attendance.add(emp.code)
        item = _attendance_row_dict(att, emp, hr_statuses.get((att.employee_code, att.attendance_date)))
        if not att.is_matched or emp is None:
            unmatched_records.append(item)
        if department and (item["department"] or "") != department:
            continue
        if location and (item["location"] or "") != location:
            continue
        if punch_state and item["punch_state"] != punch_state:
            continue
        if needle:
            hay = " ".join(
                str(x or "")
                for x in (item["employee_code"], item["employee_name"], item["department"], item["designation"], item["location"])
            ).lower()
            if needle not in hay:
                continue
        records.append(item)

    missing_employees: list[dict[str, Any]] = []
    for emp in sorted(emp_by_code.values(), key=lambda e: e.code):
        if not emp.is_active:
            continue
        if emp.code in codes_with_attendance:
            continue
        if department and (emp.department or "") != department:
            continue
        if location and (emp.location or "") != location:
            continue
        if needle:
            hay = f"{emp.code} {emp.name} {emp.department or ''} {emp.designation or ''} {emp.location or ''}".lower()
            if needle not in hay:
                continue
        missing_employees.append({
            "code": emp.code,
            "name": emp.name,
            "department": emp.department,
            "designation": emp.designation,
            "location": emp.location,
            "hod_name": emp.hod_name,
        })

    counts = Counter(r["punch_state"] for r in records)
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "summary": {
            "total_records": len(records),
            "punched": counts.get("PUNCHED", 0),
            "single_punch": counts.get("SINGLE_PUNCH_OUT_MISSING", 0) + counts.get("SINGLE_PUNCH_IN_MISSING", 0),
            "no_punch": counts.get("NO_PUNCH", 0),
            "unmatched": len(unmatched_records),
            "missing_active_employees": len(missing_employees),
        },
        "records": records,
        "unmatched_records": unmatched_records,
        "missing_employees": missing_employees,
    }
