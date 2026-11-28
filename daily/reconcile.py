"""Module 1 on Module 3 (phase P6; decisions D1 and D2): the uploaded Attendance Summary checked against Pocket HRMS.

Decision D2 keeps the uploaded files as Module 1's calculation input (the API has no shift, leave or permission data), so
nothing here changes a status, a count, a recipient or an email. This module only *compares* a stored day with what the
central workforce service (``workforce/``) knows, and lists every difference with its reason for HR:

Identity (the day's people vs the Pocket HRMS employee master, joined by upper-cased employee code):
  NOT_IN_POCKET        code not in Pocket HRMS
  INACTIVE_IN_POCKET   in Pocket HRMS but not active there (or no longer returned by it)
  NAME                 the file's name differs from Pocket HRMS
  DEPARTMENT           the department used for the day (routing master) differs from Pocket HRMS
  CATEGORY             the file's category (unit) differs from Pocket HRMS

Punches (the file's first / last punch vs the Pocket HRMS attendance API for the same date):
  MATCH                same in and out time
  IN_DIFFERS / OUT_DIFFERS / BOTH_DIFFER   times differ (minutes shown)
  ONLY_IN_FILE         the file has a punch, the API has none for that person and day
  ONLY_IN_API          the API has a punch, the file has none
  NOT_IN_API           the person is in the file but has no API record for that day

Day status (phase P11: the day vs Pocket HRMS Get Attendance for the same date):
  a cross-tab of Module 1 status x Pocket HRMS Status (and x application type) - the evidence HR needs to approve how
  Pocket HRMS values map to Module 1's counting rules; no mapping is assumed here. Per-person items, factual only:
  SHIFT_DIFFERS              the file's shift name differs from Pocket HRMS's planned shift
  APPLICATION_ONLY_IN_POCKET Pocket HRMS shows a leave / OD / WFH application; the day's files show none
  APPLICATION_ONLY_IN_FILE   the day's files show leave, on-duty or a permission; Pocket HRMS shows no application
  NOT_IN_DAY_STATUS          no Pocket HRMS day-status record for this person on this day

Data-quality items only: never labelled as misconduct. If Pocket HRMS has no data for the comparison, the section says so.
"""

from __future__ import annotations

import re
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models.daily import DayUpload, EmployeeDay
from database.models.staff import PocketAttendance, PocketDayStatus, PocketEmployee
import workforce

IDENTITY_REASON = {
    "NOT_IN_POCKET": "Employee code not found in Pocket HRMS",
    "INACTIVE_IN_POCKET": "In Pocket HRMS, but not active there",
    "NAME": "Name differs from Pocket HRMS",
    "DEPARTMENT": "Department differs from Pocket HRMS",
    "CATEGORY": "Category (unit) differs from Pocket HRMS",
}
PUNCH_REASON = {
    "IN_DIFFERS": "First punch differs from the Pocket HRMS API",
    "OUT_DIFFERS": "Last punch differs from the Pocket HRMS API",
    "BOTH_DIFFER": "First and last punch differ from the Pocket HRMS API",
    "ONLY_IN_FILE": "Punch in the uploaded file, none in the Pocket HRMS API",
    "ONLY_IN_API": "Punch in the Pocket HRMS API, none in the uploaded file",
    "NOT_IN_API": "No Pocket HRMS API record for this person on this day",
}


def _norm(v: str | None) -> str:
    return re.sub(r"\s+", " ", (v or "").strip()).casefold()


def _minutes(hhmm: str | None) -> int | None:
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", (hhmm or "").strip())
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def _diff(a: str | None, b: str | None) -> int | None:
    x, y = _minutes(a), _minutes(b)
    return None if x is None or y is None else x - y


def identity(session: Session, rows: list[EmployeeDay]) -> dict:
    if session.scalar(select(PocketEmployee.id).limit(1)) is None:
        return {"available": False, "note": "Pocket HRMS employee master is not synchronised yet - check skipped.",
                "counts": {}, "checked": 0, "items": []}
    items, counts = [], Counter()
    for r in rows:
        p = workforce.person(session, r.employee_code)
        code = workforce.norm_code(r.employee_code)
        pocket = p is not None and p.source == workforce.service.POCKET

        def add(kind: str, file_value, pocket_value) -> None:
            counts[kind] += 1
            items.append({"code": code, "name": r.employee_name or "", "kind": kind, "explanation": IDENTITY_REASON[kind],
                          "file_value": file_value, "pocket_value": pocket_value})

        if not pocket:
            add("NOT_IN_POCKET", r.employee_name or "", None)
            continue
        if not p.is_active:
            add("INACTIVE_IN_POCKET", "in the day's file", p.status if p.missing_since is None
                else f"{p.status}, not returned since {p.missing_since:%d-%b-%Y}")
        if _norm(r.employee_name) and _norm(r.employee_name) != _norm(p.name):
            add("NAME", r.employee_name, p.name)
        if _norm(r.department) and _norm(p.department) and _norm(r.department) != _norm(p.department):
            add("DEPARTMENT", r.department, p.department)
        if _norm(r.category) and _norm(p.category) and _norm(r.category) != _norm(p.category):
            add("CATEGORY", r.category, p.category)
    return {"available": True, "checked": len(rows), "counts": dict(counts),
            "items": sorted(items, key=lambda i: (i["kind"], i["code"]))}


def punches(session: Session, up: DayUpload, rows: list[EmployeeDay]) -> dict:
    api = {workforce.norm_code(a.employee_code): a for a in session.scalars(
        select(PocketAttendance).where(PocketAttendance.attendance_date == up.report_date))}
    if not api:
        return {"available": False, "note": f"No Pocket HRMS attendance synchronised for {up.report_date:%d-%b-%Y} - check skipped.",
                "counts": {}, "checked": 0, "items": []}
    items, counts = [], Counter()
    seen: set[str] = set()
    for r in rows:
        code = workforce.norm_code(r.employee_code)
        seen.add(code)
        a = api.get(code)
        f_in, f_out = r.in_time, r.out_time if (r.punches or 0) > 1 else None
        if a is None:
            kind = "NOT_IN_API"
        else:
            has_file, has_api = bool(f_in), bool(a.in_time or a.out_time)
            if not has_file and not has_api:
                kind = "MATCH"
            elif has_file and not has_api:
                kind = "ONLY_IN_FILE"
            elif has_api and not has_file:
                kind = "ONLY_IN_API"
            else:
                in_ok, out_ok = (f_in or None) == (a.in_time or None), (f_out or None) == (a.out_time or None)
                kind = "MATCH" if in_ok and out_ok else "IN_DIFFERS" if out_ok else "OUT_DIFFERS" if in_ok else "BOTH_DIFFER"
        counts[kind] += 1
        if kind != "MATCH":
            items.append({"code": code, "name": r.employee_name or "", "kind": kind, "explanation": PUNCH_REASON[kind],
                          "file_in": f_in, "file_out": f_out, "api_in": a.in_time if a else None, "api_out": a.out_time if a else None,
                          "in_minutes": _diff(f_in, a.in_time) if a else None, "out_minutes": _diff(f_out, a.out_time) if a else None,
                          "status": r.status})
    # people the API has for the day but the file does not (the file may leave some categories out)
    only_api = sorted(c for c in api if c not in seen)
    return {"available": True, "checked": len(rows), "counts": dict(counts), "items": sorted(items, key=lambda i: (i["kind"], i["code"])),
            "api_only_codes": only_api, "api_only": len(only_api)}


DAY_REASON = {
    "SHIFT_DIFFERS": "Shift in the file differs from the planned shift in Pocket HRMS",
    "APPLICATION_ONLY_IN_POCKET": "Pocket HRMS shows an application (leave / OD / WFH); the day's files show none",
    "APPLICATION_ONLY_IN_FILE": "The day's files show leave, on-duty or a permission; Pocket HRMS shows no application",
    "NOT_IN_DAY_STATUS": "No Pocket HRMS day-status record for this person on this day",
}
NO_RECORD = "(no record)"


def day_status(session: Session, up: DayUpload, rows: list[EmployeeDay]) -> dict:
    api = {workforce.norm_code(d.employee_code): d for d in session.scalars(
        select(PocketDayStatus).where(PocketDayStatus.attendance_date == up.report_date))}
    if not api:
        return {"available": False, "note": f"No Pocket HRMS day status synchronised for {up.report_date:%d-%b-%Y} - check skipped.",
                "counts": {}, "checked": 0, "items": [], "status_matrix": [], "application_matrix": []}
    items, counts = [], Counter()
    status_m, app_m = Counter(), Counter()
    for r in rows:
        code = workforce.norm_code(r.employee_code)
        d = api.get(code)
        status_m[(r.status, d.status or "(blank)" if d else NO_RECORD)] += 1
        file_app = r.leave_type or r.on_duty or r.permission
        if d is None:
            app_m[(r.status, NO_RECORD, "")] += 1
            kinds = ["NOT_IN_DAY_STATUS"]
        else:
            app_m[(r.status, d.apply_type or "(none)", d.apply_status or "")] += 1
            kinds = []
            if _norm(r.shift_name) and _norm(d.planned_shift) and _norm(r.shift_name) != _norm(d.planned_shift):
                kinds.append("SHIFT_DIFFERS")
            if d.apply_type and not file_app:
                kinds.append("APPLICATION_ONLY_IN_POCKET")
            elif file_app and not d.apply_type:
                kinds.append("APPLICATION_ONLY_IN_FILE")
        for kind in kinds:
            counts[kind] += 1
            items.append({"code": code, "name": r.employee_name or "", "kind": kind, "explanation": DAY_REASON[kind],
                          "status": r.status, "pocket_status": d.status if d else None,
                          "file_shift": r.shift_name, "pocket_shift": (d.planned_shift + (f" ({d.shift_time})" if d.shift_time else ""))
                          if d and d.planned_shift else None,
                          "file_application": ", ".join(x for x in (r.leave_type, r.on_duty, r.permission) if x) or None,
                          "pocket_application": " ".join(x for x in (d.apply_type, d.apply_status) if x) or None if d else None})
    seen = {workforce.norm_code(r.employee_code) for r in rows}
    return {"available": True, "checked": len(rows), "counts": dict(counts),
            "items": sorted(items, key=lambda i: (i["kind"], i["code"])), "api_only": sum(1 for c in api if c not in seen),
            "status_matrix": [{"module1": a, "pocket": b, "count": n} for (a, b), n in sorted(status_m.items(), key=lambda x: -x[1])],
            "application_matrix": [{"module1": a, "apply_type": b, "apply_status": c, "count": n}
                                   for (a, b, c), n in sorted(app_m.items(), key=lambda x: -x[1])]}


def reconcile_day(session: Session, up: DayUpload) -> dict:
    rows = list(session.scalars(select(EmployeeDay).where(EmployeeDay.upload_id == up.upload_id).order_by(EmployeeDay.employee_code)))
    return {"date": up.report_date.isoformat(), "employees": len(rows), "identity": identity(session, rows),
            "punches": punches(session, up, rows), "day_status": day_status(session, up, rows)}


CSV_HEAD = ["Date", "Check", "Employee code", "Name", "Kind", "Explanation", "In the file", "In Pocket HRMS"]


def csv_rows(rec: dict) -> list[list]:
    out = []
    for i in rec["identity"]["items"]:
        out.append([rec["date"], "Identity", i["code"], i["name"], i["kind"], i["explanation"], i["file_value"] or "", i["pocket_value"] or ""])
    for i in rec["punches"]["items"]:
        f = f"{i['file_in'] or '-'} / {i['file_out'] or '-'}"
        a = "" if i["api_in"] is None and i["api_out"] is None and i["kind"] == "NOT_IN_API" else f"{i['api_in'] or '-'} / {i['api_out'] or '-'}"
        out.append([rec["date"], "Punches", i["code"], i["name"], i["kind"], i["explanation"], f, a])
    for i in rec.get("day_status", {}).get("items", []):
        f = i["file_shift"] if i["kind"] == "SHIFT_DIFFERS" else i["file_application"] or i["status"]
        a = i["pocket_shift"] if i["kind"] == "SHIFT_DIFFERS" else i["pocket_application"] or i["pocket_status"] or ""
        out.append([rec["date"], "Day status", i["code"], i["name"], i["kind"], i["explanation"], f or "", a or ""])
    return out
