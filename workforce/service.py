"""Implementation of the central workforce read service (see workforce/__init__.py)."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models.daily import Employee as RoutingEmployee
from database.models.sales import SalesEmployee
from database.models.staff import PocketAttendance, PocketEmployee, PocketSyncRun

POCKET = "POCKET_HRMS"
M1_ROUTING = "M1_ROUTING_MASTER"      # HR's routing workbook (Module 1)
M2_STAFF = "M2_STAFF_LIST"            # HR's field-sales staff list (Module 2)


def norm_code(code: str | None) -> str:
    """The verified employee identifier: Pocket HRMS `Code`, trimmed and upper-cased (same rule in every module)."""
    return (code or "").strip().upper()


def _norm_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", (value or "").strip()).casefold()


@dataclass(frozen=True)
class Person:
    code: str
    name: str
    category: str | None              # Pocket HRMS Category: Head Office / Plant / Sales / AONE ...
    department: str | None
    designation: str | None
    grade: str | None
    location: str | None
    city: str | None
    state: str | None
    hod_name: str | None
    status: str                       # Pocket HRMS EmpStatus (Live, Resignation, ...) or local ACTIVE / LEFT
    is_active: bool
    date_of_joining: date | None
    last_working_date: date | None
    work_email: str | None
    missing_since: date | None        # no longer returned by Pocket HRMS since this day
    source: str                       # POCKET_HRMS, or a local master when Pocket HRMS does not know the code


@dataclass(frozen=True)
class Routing:
    """Routing data Pocket HRMS does not provide (verified: those fields are not configured in Pocket HRMS)."""
    code: str
    m1: dict | None = None            # team_lead_email (Sub split ID), hod_email, also_to, reporting_manager, routing_issue
    m2: dict | None = None            # manager / ASM / zonal / HOD names and emails, holiday_state
    sources: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class Conflict:
    code: str
    kind: str                         # NAME | DEPARTMENT | STATUS | NOT_IN_POCKET | DUPLICATE_CODE | MISSING_FROM_POCKET
    detail: str                       # plain words for HR; values only for the same employee's own record
    sources: tuple[str, ...]


def _person_from_pocket(e: PocketEmployee) -> Person:
    return Person(code=e.code, name=e.name, category=e.category, department=e.department, designation=e.designation,
                  grade=e.grade, location=e.location, city=e.city, state=e.state, hod_name=e.hod_name, status=e.emp_status,
                  is_active=e.is_active and e.missing_since is None, date_of_joining=e.date_of_joining,
                  last_working_date=e.last_working_date, work_email=e.work_email, missing_since=e.missing_since,
                  source=POCKET)


def _person_from_m1(e: RoutingEmployee) -> Person:
    return Person(code=norm_code(e.code), name=e.name, category=None, department=e.department, designation=None,
                  grade=None, location=None, city=None, state=None, hod_name=e.hod_name, status=e.status,
                  is_active=e.status != "LEFT", date_of_joining=e.date_of_joining, last_working_date=e.exit_date,
                  work_email=None, missing_since=None, source=M1_ROUTING)


def _person_from_m2(e: SalesEmployee) -> Person:
    return Person(code=norm_code(e.code), name=e.name, category=None, department=None, designation=e.designation,
                  grade=None, location=e.hq, city=None, state=e.holiday_state, hod_name=e.hod_name, status=e.status,
                  is_active=e.status != "LEFT", date_of_joining=e.date_of_joining, last_working_date=e.exit_date,
                  work_email=None, missing_since=None, source=M2_STAFF)


def person(session: Session, code: str) -> Person | None:
    """One employee. Pocket HRMS first; a local master only for codes Pocket HRMS does not (yet) know."""
    c = norm_code(code)
    if not c:
        return None
    e = session.scalar(select(PocketEmployee).where(PocketEmployee.code == c))
    if e is not None:
        return _person_from_pocket(e)
    m1 = session.scalar(select(RoutingEmployee).where(RoutingEmployee.code == c))
    if m1 is not None:
        return _person_from_m1(m1)
    m2 = session.scalar(select(SalesEmployee).where(SalesEmployee.code == c))
    return _person_from_m2(m2) if m2 is not None else None


def people(session: Session, *, category: str | None = None, active: bool | None = None,
           include_local_only: bool = False) -> list[Person]:
    """Everyone Pocket HRMS knows (optionally by category / active), plus - on request - codes only a local master has."""
    out = [_person_from_pocket(e) for e in session.scalars(select(PocketEmployee).order_by(PocketEmployee.code))]
    if include_local_only:
        known = {p.code for p in out}
        for e in session.scalars(select(RoutingEmployee)):
            if norm_code(e.code) not in known:
                known.add(norm_code(e.code))
                out.append(_person_from_m1(e))
        for e in session.scalars(select(SalesEmployee)):
            if norm_code(e.code) not in known:
                known.add(norm_code(e.code))
                out.append(_person_from_m2(e))
    if category is not None:
        out = [p for p in out if _norm_text(p.category) == _norm_text(category)]
    if active is not None:
        out = [p for p in out if p.is_active == active]
    return out


def routing(session: Session, code: str) -> Routing | None:
    c = norm_code(code)
    m1 = session.scalar(select(RoutingEmployee).where(RoutingEmployee.code == c))
    m2 = session.scalar(select(SalesEmployee).where(SalesEmployee.code == c))
    if m1 is None and m2 is None:
        return None
    m1d = None if m1 is None else {"team_lead_email": m1.team_lead_email, "hod_email": m1.hod_email, "also_to": m1.also_to,
                                   "reporting_manager": m1.reporting_manager, "routing_issue": m1.routing_issue}
    m2d = None if m2 is None else {"manager_name": m2.manager_name, "manager_email": m2.manager_email,
                                   "asm_name": m2.asm_name, "asm_email": m2.asm_email, "zonal_name": m2.zonal_name,
                                   "zonal_email": m2.zonal_email, "hod_name": m2.hod_name, "hod_email": m2.hod_email,
                                   "holiday_state": m2.holiday_state}
    return Routing(code=c, m1=m1d, m2=m2d, sources=tuple(s for s, v in ((M1_ROUTING, m1), (M2_STAFF, m2)) if v is not None))


def classification(session: Session, *, active_only: bool = True) -> dict[str, int]:
    """Workforce by Pocket HRMS Category (no hard-coded codes or rules: the category is Pocket HRMS's own value)."""
    rows = session.scalars(select(PocketEmployee))
    return dict(Counter((e.category or "Not set") for e in rows
                        if not active_only or (e.is_active and e.missing_since is None)).most_common())


def punches(session: Session, code: str, start: date, end: date) -> list[dict]:
    """Pocket HRMS punches for one employee (reference data: no present/absent verdict - the API has none)."""
    c = norm_code(code)
    rows = session.scalars(select(PocketAttendance).where(PocketAttendance.employee_code == c,
                                                          PocketAttendance.attendance_date >= start,
                                                          PocketAttendance.attendance_date <= end)
                           .order_by(PocketAttendance.attendance_date))
    return [{"date": r.attendance_date.isoformat(), "in": r.in_time, "out": r.out_time, "in_raw": r.in_raw, "out_raw": r.out_raw,
             "worked": r.total_working_hrs, "late": r.late_time, "early": r.early_time, "punch_state": r.punch_state,
             "source": POCKET} for r in rows]


def conflicts(session: Session) -> list[Conflict]:
    """Where the local masters disagree with Pocket HRMS, or a code exists in one place only - for HR to resolve."""
    pocket = {e.code: e for e in session.scalars(select(PocketEmployee))}
    if not pocket:
        return []                     # nothing synced yet: no basis for comparison
    out: list[Conflict] = []
    for local, src in ((list(session.scalars(select(RoutingEmployee))), M1_ROUTING), (list(session.scalars(select(SalesEmployee))), M2_STAFF)):
        for e in local:
            c = norm_code(e.code)
            p = pocket.get(c)
            if p is None:
                if e.status != "LEFT":
                    out.append(Conflict(c, "NOT_IN_POCKET", "Active in the local master but not in Pocket HRMS.", (src,)))
                continue
            if _norm_text(e.name) and _norm_text(e.name) != _norm_text(p.name):
                out.append(Conflict(c, "NAME", f"Name differs: local '{e.name}', Pocket HRMS '{p.name}'.", (src, POCKET)))
            if src == M1_ROUTING and e.hod_name and _norm_text(e.hod_name) != _norm_text(p.hod_name):
                out.append(Conflict(c, "HOD", (f"HOD differs: routing master '{e.hod_name}', Pocket HRMS '{p.hod_name}'." if p.hod_name
                                               else f"HOD missing in Pocket HRMS; routing master says '{e.hod_name}'."), (src, POCKET)))
            if src == M1_ROUTING and e.department and p.department and _norm_text(e.department) != _norm_text(p.department):
                out.append(Conflict(c, "DEPARTMENT", f"Department differs: local '{e.department}', Pocket HRMS '{p.department}'.",
                                    (src, POCKET)))
            local_active = e.status != "LEFT"
            if local_active != (p.is_active and p.missing_since is None):
                out.append(Conflict(c, "STATUS", f"Status differs: local {e.status}, Pocket HRMS {p.emp_status}.", (src, POCKET)))
    for c, p in pocket.items():
        if p.missing_since is not None:
            out.append(Conflict(c, "MISSING_FROM_POCKET", f"No longer returned by Pocket HRMS since {p.missing_since:%d-%b-%Y}.", (POCKET,)))
    last = session.scalar(select(PocketSyncRun).where(PocketSyncRun.sync_type == "EMPLOYEES", PocketSyncRun.status == "SUCCESS")
                          .order_by(PocketSyncRun.id.desc()))
    details = json.loads(last.details) if last is not None and last.details else {}
    for c in details.get("duplicate_codes", []):
        out.append(Conflict(c, "DUPLICATE_CODE", "Pocket HRMS returns this code more than once (letter case differs); "
                                                 "one record was kept - HR to confirm they are the same person.", (POCKET,)))
    return sorted(out, key=lambda x: (x.kind, x.code))
