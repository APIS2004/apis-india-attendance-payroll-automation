"""Routing from the API: suggestions for the routing masters, worked out from Pocket HRMS. HR applies them; nothing here
changes a recipient on its own.

Pocket HRMS has no HOD email, team-lead email or Sub split ID ("not configured for this company"), but it has:
  * the reporting manager of each person (employee master POCKETREPORTINGMANAGER, else the latest day status), and
  * each person's work email.
So a manager's email can be worked out: person -> reporting manager -> that manager's work email. A HOD's email is
suggested only when the HOD name matches exactly one source (the routing master's own HOD list, else one active
employee with that exact name).

Each suggestion: master ("HO" = daily.employee routing master, "SALES" = sales staff list), code, name, field,
current, suggested, source, kind ("fill" = the master is empty, "differs" = it holds another value; HR's value is kept
unless HR picks the suggestion), and "new" rows for Pocket HRMS staff missing from the HO routing master.
"""

from __future__ import annotations

import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from daily import employees as emp
from database.models.daily import Employee
from database.models.sales import SalesEmployee
from database.models.staff import PocketDayStatus, PocketEmployee, PocketReportingLine

HO_CATEGORIES = ("head office", "plant")
FIELD_LABEL = {"reporting_manager": "Reporting manager", "team_lead_email": "Team-lead email (Sub split ID)",
               "hod_name": "HOD", "hod_email": "HOD email", "manager_name": "Manager", "manager_email": "Manager email",
               "new": "Not in the routing master"}


def _norm(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").strip()).lower()


def _blank_hod(s: str | None) -> str | None:
    return None if _norm(s) in ("", "na", "n/a", "-") else s.strip()


def _api_facts(s: Session) -> dict[str, dict]:
    """Per active Pocket HRMS employee: name, category, department, HOD, reporting manager and that manager's email."""
    people = {p.code.upper(): p for p in s.scalars(select(PocketEmployee).where(PocketEmployee.is_active.is_(True)))}
    every = {p.code.upper(): p for p in s.scalars(select(PocketEmployee))}
    lines = {r.employee_code.upper(): r for r in s.scalars(select(PocketReportingLine))}
    latest = s.scalar(select(func.max(PocketDayStatus.attendance_date)))
    ds = {d.employee_code.upper(): d for d in s.scalars(select(PocketDayStatus).where(PocketDayStatus.attendance_date == latest))} \
        if latest else {}
    out = {}
    for code, p in people.items():
        line, day = lines.get(code), ds.get(code)
        m_code = (line.manager_code if line and line.manager_code else (day.reporting_manager_code if day else None)) or None
        m_name = (line.manager_name if line and line.manager_name else (day.reporting_manager_name if day else None)) or None
        source = "Pocket HRMS employee master" if line and (line.manager_code or line.manager_name) else \
            "Pocket HRMS day status" if m_code or m_name else None
        mgr = every.get((m_code or "").upper())
        out[code] = {"name": p.name, "category": p.category, "department": p.department, "hod": _blank_hod(p.hod_name),
                     "manager_code": m_code, "manager_name": m_name or (mgr.name if mgr else None),
                     "manager_email": (mgr.work_email or "").strip().lower() or None if mgr else None, "manager_source": source}
    return out


def _hod_email(s: Session, name: str | None, people: dict[str, PocketEmployee]) -> tuple[str | None, str | None]:
    if not name:
        return None, None
    known = sorted({h["email"] for h in emp.hod_entries(s) if _norm(h["name"]) == _norm(name) and h["email"]})
    if len(known) == 1:
        return known[0], "the routing master's HOD list"
    if len(known) > 1:
        return None, None                                            # two HODs share the name: HR must choose
    same = [p for p in people.values() if _norm(p.name) == _norm(name) and p.work_email]
    if len(same) == 1:
        return same[0].work_email.strip().lower(), "Pocket HRMS (the HOD's work email)"
    return None, None


def suggestions(s: Session) -> dict:
    facts = _api_facts(s)
    people = {p.code.upper(): p for p in s.scalars(select(PocketEmployee).where(PocketEmployee.is_active.is_(True)))}
    master = {e.code.upper(): e for e in s.scalars(select(Employee).where(Employee.status == emp.ACTIVE))}
    sales = {e.code.upper(): e for e in s.scalars(select(SalesEmployee).where(SalesEmployee.status == "ACTIVE"))}
    out: list[dict] = []

    def add(master_name, code, name, field, current, suggested, source):
        if not suggested or _norm(current) == _norm(suggested):
            return
        out.append({"id": f"{master_name}:{code}:{field}", "master": master_name, "code": code, "name": name, "field": field,
                    "label": FIELD_LABEL[field], "current": current, "suggested": suggested, "source": source,
                    "kind": "fill" if not current else "differs"})

    for code, f in sorted(facts.items()):
        if _norm(f["category"]) in HO_CATEGORIES:
            e = master.get(code)
            if e is None:
                hod_mail, _ = _hod_email(s, f["hod"], people)
                out.append({"id": f"HO:{code}:new", "master": "HO", "code": code, "name": f["name"], "field": "new",
                            "label": FIELD_LABEL["new"], "current": None, "source": "Pocket HRMS employee master",
                            "kind": "new", "suggested": {"name": f["name"], "department": f["department"], "hod_name": f["hod"],
                                                         "hod_email": hod_mail, "reporting_manager": f["manager_name"],
                                                         "team_lead_email": f["manager_email"]}})
                continue
            add("HO", code, e.name, "reporting_manager", e.reporting_manager, f["manager_name"], f["manager_source"])
            add("HO", code, e.name, "team_lead_email", e.team_lead_email, f["manager_email"],
                "reporting manager's work email (Pocket HRMS)" if f["manager_email"] else None)
            if not e.hod_name:
                add("HO", code, e.name, "hod_name", e.hod_name, f["hod"], "Pocket HRMS employee master")
            if not e.hod_email:
                mail, src = _hod_email(s, e.hod_name or f["hod"], people)
                add("HO", code, e.name, "hod_email", e.hod_email, mail, src)
        elif _norm(f["category"]) == "sales" and code in sales:
            se = sales[code]
            add("SALES", code, se.name, "manager_name", se.manager_name, f["manager_name"], f["manager_source"])
            add("SALES", code, se.name, "manager_email", se.manager_email, f["manager_email"],
                "reporting manager's work email (Pocket HRMS)" if f["manager_email"] else None)

    counts = {k: sum(1 for x in out if x["kind"] == k) for k in ("fill", "differs", "new")}
    return {"items": out, "counts": counts}


def apply(s: Session, ids: list[str], actor: str) -> dict:
    """Apply the suggestions HR picked, through the masters' own create / update (validated, history kept)."""
    from sales import staff as sales_staff

    wanted = set(ids)
    picked = [x for x in suggestions(s)["items"] if x["id"] in wanted]
    done, failed = [], []
    for x in picked:
        try:
            if x["master"] == "HO" and x["field"] == "new":
                emp.create(s, {"code": x["code"], **{k: v for k, v in x["suggested"].items() if v}}, actor)
            elif x["master"] == "HO":
                emp.update(s, x["code"], {x["field"]: x["suggested"]}, actor)
            else:
                sales_staff.update(s, x["code"], {x["field"]: x["suggested"]}, actor)
            done.append(x["id"])
        except (emp.EmployeeError, LookupError, ValueError) as exc:
            failed.append({"id": x["id"], "error": str(exc)})
    return {"applied": done, "failed": failed, "not_found": sorted(wanted - {x["id"] for x in picked})}
