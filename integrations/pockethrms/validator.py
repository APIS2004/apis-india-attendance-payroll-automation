"""Validation and normalization for Pocket HRMS Employee Master & Attendance payloads."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from integrations.pockethrms.errors import PocketHRMSEmptyResponseError, PocketHRMSInvalidResponseError

_BLANK_TOKENS = frozenset({"", "-", "--", "na", "n/a", "null", "none"})
_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})(?::\d{2})?$")
_UNSWIPED_TOKENS = frozenset({"unswiped", "unswipe"})


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    s = re.sub(r"\s+", " ", str(value)).strip()
    if s.lower() in _BLANK_TOKENS:
        return None
    return s


def _clean_raw_punch(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def _parse_hhmm(value: Any) -> str | None:
    s = _clean_str(value)
    if not s or s.lower() in _UNSWIPED_TOKENS:
        return None
    m = _TIME_RE.match(s)
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    if hh > 23 or mm > 59:
        return None
    return f"{hh:02d}:{mm:02d}"


def _parse_duration(value: Any) -> str | None:
    s = _clean_str(value)
    if not s:
        return None
    m = _TIME_RE.match(s)
    if not m:
        return s
    return f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"


def _parse_emp_date(value: Any) -> date | None:
    s = _clean_str(value)
    if not s:
        return None
    # Pocket HRMS EmployeeMaster returns ISO timestamps like '2017-03-08T00:00:00'
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            d = datetime.strptime(s[:19] if "T" in s and fmt.startswith("%Y-%m-%dT") else s, fmt).date()
            # Ignore sentinel dates like 1900-01-01 if ever returned
            if d.year < 1950:
                return None
            return d
        except ValueError:
            continue
    return None


def _parse_att_date(value: Any) -> date | None:
    s = _clean_str(value)
    if not s:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _assemble_name(row: dict[str, Any], code: str) -> tuple[str, str | None, str | None, str | None]:
    first = _clean_str(row.get("FName"))
    middle = _clean_str(row.get("MName"))
    last = _clean_str(row.get("LName"))
    legacy = _clean_str(row.get("Name"))
    parts = [p for p in (first, middle, last) if p]
    full = " ".join(parts) if parts else (legacy or code)
    return full, first, middle, last


@dataclass(frozen=True)
class EmployeeRecord:
    code: str
    name: str
    first_name: str | None
    middle_name: str | None
    last_name: str | None
    company: str | None
    category: str | None
    department: str | None
    designation: str | None
    grade: str | None
    branch: str | None
    location: str | None
    city: str | None
    state: str | None
    cost_centre: str | None
    hod_name: str | None
    emp_status: str
    is_active: bool
    date_of_joining: date | None
    confirmation_date: date | None
    resignation_date: date | None
    last_working_date: date | None
    work_email: str | None
    raw_hash: str


@dataclass(frozen=True)
class AttendanceRecord:
    employee_code: str
    employee_name: str | None
    designation: str | None
    grade: str | None
    attendance_date: date
    in_time: str | None
    out_time: str | None
    in_raw: str | None
    out_raw: str | None
    early_time: str | None
    late_time: str | None
    total_working_hrs: str | None
    ot_hours: str | None
    normal_working_hours: str | None
    normal_working_hours_woho: str | None
    punch_state: str


@dataclass(frozen=True)
class EmployeeBatch:
    records: list[EmployeeRecord]
    total_raw: int
    duplicates_skipped: int
    partial_skipped: int
    duplicate_codes: tuple[str, ...] = ()     # codes Pocket HRMS returned more than once (case-insensitive), for HR review


@dataclass(frozen=True)
class AttendanceBatch:
    records: list[AttendanceRecord]
    total_raw: int
    duplicates_skipped: int
    partial_skipped: int


def _employee_rank(rec: EmployeeRecord) -> tuple[int, str, int]:
    """Deterministically rank duplicate employee codes: Live > newest DOJ > most populated fields."""
    populated = sum(
        1
        for v in (
            rec.department, rec.designation, rec.location, rec.hod_name,
            rec.grade, rec.work_email, rec.city, rec.state,
        )
        if v
    )
    doj = rec.date_of_joining.isoformat() if rec.date_of_joining else ""
    return (1 if rec.is_active else 0, doj, populated)


def _compute_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _classify_punch_state(in_time: str | None, out_time: str | None, in_raw: str | None, out_raw: str | None) -> str:
    in_unswiped = (in_raw or "").strip().lower() in _UNSWIPED_TOKENS
    out_unswiped = (out_raw or "").strip().lower() in _UNSWIPED_TOKENS
    if in_time and out_time:
        return "PUNCHED"
    if in_time and (out_unswiped or not out_time):
        return "SINGLE_PUNCH_OUT_MISSING"
    if out_time and (in_unswiped or not in_time):
        return "SINGLE_PUNCH_IN_MISSING"
    return "NO_PUNCH"


class ResponseValidator:
    """Validates and normalizes Pocket HRMS JSON responses."""

    @staticmethod
    def ensure_list_payload(data: Any, *, endpoint_name: str) -> list[dict[str, Any]]:
        if isinstance(data, dict):
            if data.get("success") is False:
                msg = _clean_str(data.get("message")) or f"{endpoint_name} returned an error response."
                raise PocketHRMSInvalidResponseError(msg)
            raise PocketHRMSInvalidResponseError(f"{endpoint_name} returned an object instead of a JSON array.")
        if not isinstance(data, list):
            raise PocketHRMSInvalidResponseError(f"{endpoint_name} returned unexpected JSON type {type(data).__name__}.")
        return data

    def validate_employees(self, raw_rows: list[Any]) -> EmployeeBatch:
        if not raw_rows:
            raise PocketHRMSEmptyResponseError("Employee Master API returned an empty list; existing records preserved.")

        by_code: dict[str, EmployeeRecord] = {}
        duplicates = 0
        partial = 0
        dup_codes: set[str] = set()

        for row in raw_rows:
            if not isinstance(row, dict):
                partial += 1
                continue
            raw_code = _clean_str(row.get("Code"))
            if not raw_code:
                partial += 1
                continue
            code = raw_code.upper()
            name, first, middle, last = _assemble_name(row, code)
            emp_status = _clean_str(row.get("EmpStatus")) or "Unknown"
            is_active = emp_status.lower() == "live"

            canonical = {
                "code": code,
                "name": name,
                "first_name": first,
                "middle_name": middle,
                "last_name": last,
                "company": _clean_str(row.get("Company")),
                "category": _clean_str(row.get("Category")),
                "department": _clean_str(row.get("Department")),
                "designation": _clean_str(row.get("Designation")),
                "grade": _clean_str(row.get("Grade")),
                "branch": _clean_str(row.get("Branch")),
                "location": _clean_str(row.get("Location")),
                "city": _clean_str(row.get("City")),
                "state": _clean_str(row.get("State")),
                "cost_centre": _clean_str(row.get("CostCentre")),
                "hod_name": _clean_str(row.get("HOD")),
                "emp_status": emp_status,
                "is_active": is_active,
                "date_of_joining": _parse_emp_date(row.get("DateOfJoining")),
                "confirmation_date": _parse_emp_date(row.get("ConfirmationDate")),
                "resignation_date": _parse_emp_date(row.get("ResignationDate")),
                "last_working_date": _parse_emp_date(row.get("LastWorkingDate")),
                "work_email": _clean_str(row.get("Email")),
            }
            rec = EmployeeRecord(**canonical, raw_hash=_compute_hash(canonical))
            if code in by_code:
                duplicates += 1
                dup_codes.add(code)
                if _employee_rank(rec) > _employee_rank(by_code[code]):
                    by_code[code] = rec
            else:
                by_code[code] = rec

        if not by_code:
            raise PocketHRMSInvalidResponseError(
                "Employee Master API response contained no records with valid employee Code identifiers."
            )

        return EmployeeBatch(
            records=sorted(by_code.values(), key=lambda r: r.code),
            total_raw=len(raw_rows),
            duplicates_skipped=duplicates,
            partial_skipped=partial,
            duplicate_codes=tuple(sorted(dup_codes)),
        )

    def validate_attendance(self, raw_rows: list[Any]) -> AttendanceBatch:
        by_key: dict[tuple[str, date], AttendanceRecord] = {}
        duplicates = 0
        partial = 0

        for row in raw_rows:
            if not isinstance(row, dict):
                partial += 1
                continue
            raw_code = _clean_str(row.get("EmployeeCode"))
            att_date = _parse_att_date(row.get("Date"))
            if not raw_code or att_date is None:
                partial += 1
                continue

            code = raw_code.upper()
            in_raw = _clean_raw_punch(row.get("InTime"))
            out_raw = _clean_raw_punch(row.get("OutTime"))
            in_time = _parse_hhmm(in_raw)
            out_time = _parse_hhmm(out_raw)

            rec = AttendanceRecord(
                employee_code=code,
                employee_name=_clean_str(row.get("EmployeeName")),
                designation=_clean_str(row.get("Designation")),
                grade=_clean_str(row.get("Grade")),
                attendance_date=att_date,
                in_time=in_time,
                out_time=out_time,
                in_raw=in_raw,
                out_raw=out_raw,
                early_time=_parse_duration(row.get("EarlyTime")),
                late_time=_parse_duration(row.get("LateTime")),
                total_working_hrs=_parse_duration(row.get("TotalWorkingHrs")),
                ot_hours=_parse_duration(row.get("OTHours")),
                normal_working_hours=_parse_duration(row.get("NormalWorkingHours")),
                normal_working_hours_woho=_parse_duration(row.get("NormalWorkingHoursWOHO")),
                punch_state=_classify_punch_state(in_time, out_time, in_raw, out_raw),
            )
            key = (code, att_date)
            if key in by_key:
                duplicates += 1
            by_key[key] = rec

        if raw_rows and not by_key:
            raise PocketHRMSInvalidResponseError(
                "Attendance API response contained no records with valid EmployeeCode and Date."
            )

        return AttendanceBatch(
            records=sorted(by_key.values(), key=lambda r: (r.attendance_date, r.employee_code)),
            total_raw=len(raw_rows),
            duplicates_skipped=duplicates,
            partial_skipped=partial,
        )
