"""Controlled synchronization and query services for Pocket HRMS Staff & Employee Management."""

from __future__ import annotations

import logging
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import and_, desc, select
from sqlalchemy.orm import Session

from core.timeutils import now_utc
from database.models.daily import DayUpload, Employee as RoutingEmployee, EmployeeDay
from database.models.staff import PocketAttendance, PocketEmployee, PocketSyncRun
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

    existing = {e.code: e for e in session.scalars(select(PocketEmployee))}
    ts = now_utc()
    inserted = updated = unchanged = 0
    new_codes: set[str] = set()

    for rec in batch.records:
        cur = existing.get(rec.code)
        if cur is None:
            row = PocketEmployee(code=rec.code, name=rec.name, emp_status=rec.emp_status, raw_hash=rec.raw_hash, synced_at=ts, created_at=ts, updated_at=ts)
            _apply_employee_fields(row, rec, ts)
            session.add(row)
            existing[rec.code] = row
            new_codes.add(rec.code)
            inserted += 1
        elif cur.raw_hash != rec.raw_hash:
            _apply_employee_fields(cur, rec, ts)
            cur.updated_at = ts
            updated += 1
        else:
            cur.synced_at = ts
            unchanged += 1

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
    run.finished_at = now_utc()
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
            _apply_attendance_fields(cur, rec, matched, ts)
            updated += 1
        else:
            cur.synced_at = ts
            unchanged += 1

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


def _employee_to_dict(emp: PocketEmployee, routing_managers: dict[str, str]) -> dict[str, Any]:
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
        "reporting_manager": routing_managers.get(emp.code),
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
    routing_managers = _routing_managers_by_code(session)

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
    items = [_employee_to_dict(e, routing_managers) for e in filtered[start : start + page_size]]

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

    routing_managers = _routing_managers_by_code(session)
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
            "reporting_manager_source": "local_routing_master" if rm else None,
        },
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
