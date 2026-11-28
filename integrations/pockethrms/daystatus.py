"""Validation for the Pocket HRMS endpoints added in phase P11 (vendor reference "Pocket HRMS Attendance APIs - Reference",
25-Nov-2026): GetAttendance (day status, shift, applications), GetHolidays and GetPunchStatus.

Only the fields named in that reference are read; nothing is guessed. Field names are matched without regard to letter
case because the reference itself mixes styles (``holidayDate``, ``EmployeeCode``).

Never stored (privacy, as for Module 2): check-in / check-out location, latitude and longitude, device id and leave
balance. ``Remarks`` is kept only when it is one of the application-status words (Approved, Pending, ...); free text is
dropped and counted, never stored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from integrations.pockethrms.errors import PocketHRMSInvalidResponseError
from integrations.pockethrms.validator import _clean_str, _parse_att_date, _parse_duration, _parse_emp_date, _parse_hhmm

# Remarks values that are application statuses (anything else is free text and is not stored)
STATUS_WORDS = {
    "approved": "Approved", "approve": "Approved", "pending": "Pending", "applied": "Applied", "rejected": "Rejected",
    "reject": "Rejected", "cancelled": "Cancelled", "canceled": "Cancelled", "cancel": "Cancelled", "withdrawn": "Withdrawn",
    "partially approved": "Partially approved", "declined": "Rejected",
}
_SHIFT_TIME = re.compile(r"^\s*(\d{1,2}:\d{2})\s*[-–to]+\s*(\d{1,2}:\d{2})\s*$", re.IGNORECASE)
_WRAPPERS = ("data", "result", "results", "items", "records", "holidays", "list")


def _ci(row: dict[str, Any]) -> dict[str, Any]:
    return {str(k).lower(): v for k, v in row.items()}


def _first(row: dict[str, Any], *names: str) -> Any:
    for n in names:
        if n.lower() in row:
            return row[n.lower()]
    return None


def unwrap_list(data: Any, *, endpoint_name: str) -> list[Any]:
    """A JSON array, or an object holding one under a usual wrapper key ({"data": [...]})."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        if data.get("success") is False or data.get("Success") is False:
            msg = _clean_str(data.get("message") or data.get("Message")) or f"{endpoint_name} returned an error response."
            raise PocketHRMSInvalidResponseError(f"{endpoint_name}: {msg}"[:300])
        low = _ci(data)
        for k in _WRAPPERS:
            if isinstance(low.get(k), list):
                return low[k]
        raise PocketHRMSInvalidResponseError(f"{endpoint_name} returned an object without a list of records.")
    raise PocketHRMSInvalidResponseError(f"{endpoint_name} returned unexpected JSON type {type(data).__name__}.")


def _status_word(v: Any) -> str | None:
    s = _clean_str(v)
    return STATUS_WORDS.get(s.casefold()) if s else None


def _shift_window(v: Any) -> tuple[str | None, str | None]:
    m = _SHIFT_TIME.match(_clean_str(v) or "")
    return (_parse_hhmm(m.group(1)), _parse_hhmm(m.group(2))) if m else (None, None)


def _upper(v: Any) -> str | None:
    s = _clean_str(v)
    return s.upper() if s else None


@dataclass(frozen=True)
class DayStatusRecord:
    employee_code: str
    attendance_date: date
    status: str | None
    planned_shift: str | None
    shift_time: str | None
    shift_start: str | None
    shift_end: str | None
    in_time: str | None
    out_time: str | None
    total_working_hrs: str | None
    reporting_manager_code: str | None
    reporting_manager_name: str | None
    apply_type: str | None
    apply_date: date | None
    apply_status: str | None
    accepted_date: date | None
    accepted_manager_code: str | None
    accepted_manager_name: str | None
    total_working_days: str | None


@dataclass(frozen=True)
class DayStatusBatch:
    records: list[DayStatusRecord]
    total_raw: int
    duplicates_skipped: int
    partial_skipped: int
    free_text_remarks: int          # Remarks that were not a status word (dropped, not stored)


def validate_day_status(raw_rows: list[Any]) -> DayStatusBatch:
    by_key: dict[tuple[str, date], DayStatusRecord] = {}
    dup = partial = free_text = 0
    for raw in raw_rows:
        if not isinstance(raw, dict):
            partial += 1
            continue
        row = _ci(raw)
        code = _upper(_first(row, "EmployeeCode", "Code"))
        day = _parse_att_date(_first(row, "AttendanceDate", "Date"))
        if not code or day is None:
            partial += 1
            continue
        remarks = _first(row, "Remarks")
        word = _status_word(remarks)
        if word is None and _clean_str(remarks):
            free_text += 1
        shift_time = _clean_str(_first(row, "PlannedShiftTime"))
        start, end = _shift_window(shift_time)
        rec = DayStatusRecord(
            employee_code=code, attendance_date=day, status=_clean_str(_first(row, "Status")),
            planned_shift=_clean_str(_first(row, "PlannedShift")), shift_time=shift_time, shift_start=start, shift_end=end,
            in_time=_parse_hhmm(_first(row, "InTime")), out_time=_parse_hhmm(_first(row, "OutTime")),
            total_working_hrs=_parse_duration(_first(row, "TotalWorkingHrs")),
            reporting_manager_code=_upper(_first(row, "ReportingManagerCode")),
            reporting_manager_name=_clean_str(_first(row, "ReportingManagerName")),
            apply_type=_clean_str(_first(row, "ApplyType")), apply_date=_parse_emp_date(_first(row, "ApplyDate")),
            apply_status=word, accepted_date=_parse_emp_date(_first(row, "AcceptedDate")),
            accepted_manager_code=_upper(_first(row, "AcceptedManagerCode")),
            accepted_manager_name=_clean_str(_first(row, "AcceptedManagerName")),
            total_working_days=_clean_str(_first(row, "TotalWorkingDays")),
        )
        if (code, day) in by_key:
            dup += 1
        by_key[(code, day)] = rec
    if raw_rows and not by_key:
        raise PocketHRMSInvalidResponseError("Get Attendance response contained no records with an employee code and date.")
    return DayStatusBatch(records=sorted(by_key.values(), key=lambda r: (r.attendance_date, r.employee_code)),
                          total_raw=len(raw_rows), duplicates_skipped=dup, partial_skipped=partial, free_text_remarks=free_text)


@dataclass(frozen=True)
class HolidayRecord:
    location: str
    holiday_date: date
    name: str | None
    is_optional: bool


def _bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    return (_clean_str(v) or "").casefold() in {"true", "yes", "y", "1", "optional"}


def validate_holidays(raw_rows: list[Any]) -> tuple[list[HolidayRecord], int]:
    """Returns (records, rows skipped). A row needs a date; a missing location is kept as "Company"."""
    out: dict[tuple[str, date], HolidayRecord] = {}
    skipped = 0
    for raw in raw_rows:
        if not isinstance(raw, dict):
            skipped += 1
            continue
        row = _ci(raw)
        d = _parse_emp_date(_first(row, "holidayDate", "HolidayDate", "Date"))
        if d is None:
            skipped += 1
            continue
        loc = _clean_str(_first(row, "location", "Location")) or "Company"
        name = _clean_str(_first(row, "holidayName", "HolidayName", "Holiday", "Name", "Description", "Festival"))
        out[(loc, d)] = HolidayRecord(location=loc, holiday_date=d, name=name,
                                      is_optional=_bool(_first(row, "isOptional", "IsOptional", "Optional")))
    return sorted(out.values(), key=lambda h: (h.holiday_date, h.location)), skipped


def parse_punch_status(data: Any) -> bool:
    """GetPunchStatus: "true if punched in, otherwise false". Accepts a bare boolean or "true"/"false", or an object with
    exactly one boolean value."""
    if isinstance(data, bool):
        return data
    if isinstance(data, str) and data.strip().casefold() in {"true", "false"}:
        return data.strip().casefold() == "true"
    if isinstance(data, dict):
        bools = [v for v in data.values() if isinstance(v, bool)]
        if len(bools) == 1:
            return bools[0]
    raise PocketHRMSInvalidResponseError("Get Punch Status returned a value that is not true / false.")
