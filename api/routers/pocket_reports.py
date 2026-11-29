"""Phase P12: more Pocket HRMS data for HR (vendor catalogue "Pocket HRMS API" v1.4), all read-only.

  /payroll/salaries          latest processed salary per employee (net, gross, total deductions) - VIEW_PAYROLL
  /reports/timesheets        timesheet entries with approval status (live from Pocket HRMS)     - VIEW_INSIGHTS
  /reports/projects|clients  projects and clients (live)                                        - VIEW_INSIGHTS
  /reports/expenses          HR expense claims (live)                                            - VIEW_PAYROLL

Live reports are fetched on request by the backend and are not stored. Salary figures are stored per employee and month
(pocket_salary) only when someone with VIEW_PAYROLL asks for a refresh; every view and refresh is in the audit log.
Pocket HRMS errors are reported by kind only, never with the key or the raw response.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.deps import get_db, get_settings, require
from core.config import Settings
from core.timeutils import today_ist
from database.models.staff import PocketEmployee, PocketSalary
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.errors import PocketHRMSError
from security.audit import record_activity
from security.permissions import Perm, Principal

router = APIRouter(tags=["pocket-reports"])
MAX_ROWS = 5000
MAX_REFRESH = 200


def _client():
    from integrations.pockethrms.client import PocketHRMSClient

    if not AuthenticationManager().is_configured:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Pocket HRMS token is not configured on this server.")
    return PocketHRMSClient(max_retries=1)


def _live(call):
    try:
        return call()
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    except PocketHRMSError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Pocket HRMS did not answer ({exc.kind}).") from None


def _scalar(v):
    if v is None or isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, (dict, list)):
        return None                                          # nested objects are not shown
    return str(v)[:500]


def _table(rows: list) -> dict:
    """Rows as Pocket HRMS returns them (column names from the data - nothing renamed or invented)."""
    clean = [{str(k): _scalar(v) for k, v in r.items() if not isinstance(v, (dict, list))} for r in rows if isinstance(r, dict)]
    cols: list[str] = []
    for r in clean:
        for k in r:
            if k not in cols:
                cols.append(k)
    return {"columns": cols, "rows": clean[:MAX_ROWS], "total": len(clean), "truncated": len(clean) > MAX_ROWS}


def _range(from_date: date | None, to_date: date | None, default_days: int) -> tuple[date, date]:
    end = to_date or today_ist()
    start = from_date or end - timedelta(days=default_days - 1)
    if end < start:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "to_date must not be before from_date.")
    return start, end


# ---------------------------------------------------------------- timesheets, projects, clients (VIEW_INSIGHTS)
@router.get("/reports/timesheets")
def timesheets(from_date: date | None = None, to_date: date | None = None, employee_code: str | None = Query(None, max_length=50),
               status_: str | None = Query(None, alias="status", max_length=30), project: str | None = Query(None, max_length=100),
               _: Principal = Depends(require(Perm.VIEW_INSIGHTS))) -> dict:
    start, end = _range(from_date, to_date, 7)
    rows = _live(lambda: _client().reports.timesheets(start, end, employeeCode=(employee_code or "").strip().upper(),
                                                      status=status_ or "", projectName=project or ""))
    out = _table(rows)
    hours: dict[str, float] = defaultdict(float)
    for r in out["rows"]:
        low = {k.lower(): v for k, v in r.items()}
        hm = str(low.get("hourstime") or "")
        if ":" in hm:
            h, m = hm.split(":", 1)
            if h.strip().isdigit() and m.strip()[:2].isdigit():
                hours[str(low.get("projectname") or low.get("projectcode") or "(no project)")] += int(h) + int(m.strip()[:2]) / 60
    return {**out, "from": start.isoformat(), "to": end.isoformat(),
            "hours_by_project": sorted(({"project": k, "hours": round(v, 2)} for k, v in hours.items()), key=lambda x: -x["hours"])}


@router.get("/reports/projects")
def projects(status_: str | None = Query(None, alias="status", max_length=40), _: Principal = Depends(require(Perm.VIEW_INSIGHTS))) -> dict:
    return _table(_live(lambda: _client().reports.projects(projectStatus=status_ or "")))


@router.get("/reports/clients")
def clients(_: Principal = Depends(require(Perm.VIEW_INSIGHTS))) -> dict:
    return _table(_live(lambda: _client().reports.clients()))


# ---------------------------------------------------------------- expense claims (VIEW_PAYROLL)
@router.get("/reports/expenses")
def expenses(from_date: date | None = None, to_date: date | None = None,
             status_: str = Query("All", alias="status", max_length=30),
             principal: Principal = Depends(require(Perm.VIEW_PAYROLL)), db: Session = Depends(get_db)) -> dict:
    start, end = _range(from_date, to_date, 31)
    if (end - start).days > 366:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose at most one year.")
    out = _table(_live(lambda: _client().reports.expenses(start, end, status_)))
    record_activity(db, "POCKET_EXPENSE_REPORT", "SUCCESS", username=principal.username,
                    detail={"from": start.isoformat(), "to": end.isoformat(), "rows": out["total"]})
    return {**out, "from": start.isoformat(), "to": end.isoformat()}


# ---------------------------------------------------------------- latest salary (VIEW_PAYROLL)
def _num(v):
    return float(v) if v is not None else None


@router.get("/payroll/salaries")
def salaries(month: str | None = Query(None, pattern=r"^\d{4}-\d{2}$"), principal: Principal = Depends(require(Perm.VIEW_PAYROLL)),
             db: Session = Depends(get_db)) -> dict:
    months = sorted({m for (m,) in db.execute(select(PocketSalary.fetch_month).distinct())}, reverse=True)
    month = month or (months[0] if months else today_ist().strftime("%Y-%m"))
    emps = {e.code: e for e in db.scalars(select(PocketEmployee))}
    rows, by_dept = [], defaultdict(lambda: {"employees": 0, "net_pay": 0.0, "gross": 0.0, "total_deductions": 0.0})
    for s in db.scalars(select(PocketSalary).where(PocketSalary.fetch_month == month).order_by(PocketSalary.employee_code)):
        e = emps.get(s.employee_code)
        dept = (e.department if e else None) or "Not set"
        r = {"code": s.employee_code, "name": e.name if e else None, "department": dept, "category": e.category if e else None,
             "net_pay": _num(s.net_pay), "gross": _num(s.gross), "total_deductions": _num(s.total_deductions),
             "has_payroll": s.has_payroll, "fetched_at": s.fetched_at.isoformat(), "fetched_by": s.fetched_by}
        rows.append(r)
        if s.has_payroll:
            d = by_dept[dept]
            d["employees"] += 1
            for k in ("net_pay", "gross", "total_deductions"):
                d[k] += r[k] or 0.0
    with_pay = [r for r in rows if r["has_payroll"]]
    record_activity(db, "PAYROLL_SALARY_VIEW", "SUCCESS", username=principal.username, detail={"month": month, "rows": len(rows)})
    return {"month": month, "months": months, "employees": rows, "with_payroll": len(with_pay),
            "without_payroll": len(rows) - len(with_pay),
            "totals": {k: round(sum(r[k] or 0 for r in with_pay), 2) for k in ("net_pay", "gross", "total_deductions")},
            "by_department": sorted(({"department": k, **{kk: round(vv, 2) if isinstance(vv, float) else vv for kk, vv in v.items()}}
                                     for k, v in by_dept.items()), key=lambda x: -x["gross"]),
            "source": "Pocket HRMS Get Latest Salary (latest processed payroll): net pay, gross, total deductions only",
            "active_employees": sum(1 for e in emps.values() if e.is_active and e.missing_since is None)}


class RefreshIn(BaseModel):
    codes: list[str] = Field(default_factory=list, max_length=MAX_REFRESH)
    department: str | None = Field(None, max_length=150)


@router.post("/payroll/salaries/refresh")
def refresh(body: RefreshIn, principal: Principal = Depends(require(Perm.VIEW_PAYROLL)), settings: Settings = Depends(get_settings),
            db: Session = Depends(get_db)) -> dict:
    """Fetch the latest salary for some employees now (at most 200: one call each). The whole company is refreshed with
    `main.py pocket-salary` on the server."""
    from api.routers.staff import _exclusive
    from integrations.pockethrms.mastersync import refresh_salaries

    codes = [c.strip().upper() for c in body.codes if c.strip()]
    if body.department:
        codes += [c for (c,) in db.execute(select(PocketEmployee.code).where(PocketEmployee.department == body.department,
                                                                              PocketEmployee.is_active.is_(True)))]
    codes = sorted(set(codes))
    if not codes:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose employee codes or a department.")
    if len(codes) > MAX_REFRESH:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"{len(codes)} employees: at most {MAX_REFRESH} at a time here; use `main.py pocket-salary` for everyone.")
    known = set(db.scalars(select(PocketEmployee.code).where(PocketEmployee.code.in_(codes))))
    unknown = [c for c in codes if c not in known]
    if unknown:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Not in the Pocket HRMS directory: {', '.join(unknown[:10])}")
    with _exclusive(settings):
        outcome = refresh_salaries(db, principal.username, codes, client=_client())
    record_activity(db, "PAYROLL_SALARY_REFRESH", outcome.status, username=principal.username, detail={"employees": len(codes)})
    return outcome.to_dict()


# ---------------------------------------------------------------- payroll check (P13, VIEW_PAYROLL)
@router.get("/payroll/check")
def payroll_check(month: str | None = Query(None, pattern=r"^\d{4}-\d{2}$"),
                  salary_month: str | None = Query(None, pattern=r"^\d{4}-\d{2}$"),
                  principal: Principal = Depends(require(Perm.VIEW_PAYROLL)), db: Session = Depends(get_db)) -> dict:
    """Attendance for a month (Modules 1 and 2) next to what Pocket HRMS paid. Facts only; no pay is calculated."""
    from payroll.check import check

    if month is None:
        first = today_ist().replace(day=1)
        month = (first - timedelta(days=1)).strftime("%Y-%m")            # default: the previous month
    out = check(db, month, salary_month)
    record_activity(db, "PAYROLL_CHECK_VIEW", "SUCCESS", username=principal.username,
                    detail={"month": month, "salary_month": out["salary_month"], "to_check": out["to_check"]})
    return out
