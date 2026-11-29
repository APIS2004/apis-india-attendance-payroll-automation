"""Payroll check (phase P13): each employee's attendance for a month, from Modules 1 and 2, next to what Pocket HRMS paid
(Get Latest Salary snapshots, P12). Facts and comparisons only - no pay is calculated and nothing is called an error.

Checks ("to check" items for HR before salaries are released):
  ABSENT_GROSS_UNCHANGED  absent day(s) this month, and gross is the same as in the previous salary snapshot
  NO_PROCESSED_PAYROLL    attendance recorded this month, but Pocket HRMS has no processed payroll for the person
  PAID_NO_ATTENDANCE      processed payroll, but no attendance recorded this month (while days were recorded for others)
  PAID_AFTER_LEAVING      processed payroll, and Pocket HRMS's last working date is before the month
  MISSING_PUNCHES_OPEN    missing punches recorded this month (regularise before payroll)
"""

from __future__ import annotations

import calendar
from collections import Counter, defaultdict
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models.daily import DayUpload, EmployeeDay
from database.models.sales import SalesDayUpload, SalesEmployeeDay
from database.models.staff import PocketEmployee, PocketSalary

CHECK_LABEL = {
    "ABSENT_GROSS_UNCHANGED": "Absent this month; gross same as the previous salary snapshot",
    "NO_PROCESSED_PAYROLL": "Attendance recorded, but no processed payroll in Pocket HRMS",
    "PAID_NO_ATTENDANCE": "Processed payroll, but no attendance recorded this month",
    "PAID_AFTER_LEAVING": "Processed payroll after the last working date",
    "MISSING_PUNCHES_OPEN": "Missing punches this month (regularise before payroll)",
}
M1_KEYS = ("PRESENT", "MISSING_PUNCH", "ON_DUTY", "WFH", "HALF_DAY", "LEAVE", "ABSENT", "WEEK_OFF", "HOLIDAY", "NOT_TRACKED")


def _month(month: str) -> tuple[date, date]:
    y, m = (int(x) for x in month.split("-"))
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def _f(v):
    return float(v) if v is not None else None


def check(session: Session, month: str, salary_month: str | None = None) -> dict:
    start, end = _month(month)
    m1_days = list(session.scalars(select(DayUpload).where(DayUpload.is_current.is_(True), DayUpload.report_date >= start,
                                                           DayUpload.report_date <= end)))
    m2_days = list(session.scalars(select(SalesDayUpload).where(SalesDayUpload.is_current.is_(True),
                                                                SalesDayUpload.report_date >= start, SalesDayUpload.report_date <= end)))
    att: dict[str, Counter] = defaultdict(Counter)
    for code, st in session.execute(select(EmployeeDay.employee_code, EmployeeDay.status)
                                    .where(EmployeeDay.upload_id.in_([u.upload_id for u in m1_days] or [-1]))):
        att[code.upper()][st] += 1
        att[code.upper()]["_days"] += 1
    for code, st in session.execute(select(SalesEmployeeDay.code, SalesEmployeeDay.status)
                                    .where(SalesEmployeeDay.upload_id.in_([u.upload_id for u in m2_days] or [-1]))):
        c = att[code.upper()]
        c["SALES_" + st] += 1
        c["_days"] += 1
        if st == "ABSENT":
            c["ABSENT"] += 1

    snaps = sorted({m for (m,) in session.execute(select(PocketSalary.fetch_month).distinct())}, reverse=True)
    salary_month = salary_month or (snaps[0] if snaps else None)
    prev_month = next((m for m in snaps if salary_month and m < salary_month), None)
    sal = {s.employee_code: s for s in session.scalars(select(PocketSalary).where(PocketSalary.fetch_month == salary_month))} \
        if salary_month else {}
    prev = {s.employee_code: s for s in session.scalars(select(PocketSalary).where(PocketSalary.fetch_month == prev_month))} \
        if prev_month else {}
    emps = {e.code: e for e in session.scalars(select(PocketEmployee))}
    any_attendance = bool(m1_days or m2_days)

    codes = set(att) | set(sal) | {c for c, e in emps.items() if e.is_active and e.missing_since is None}
    rows, counts = [], Counter()
    for code in sorted(codes):
        e, a, s, p = emps.get(code), att.get(code, Counter()), sal.get(code), prev.get(code)
        paid = bool(s and s.has_payroll)
        checks = []
        if a["ABSENT"] and paid and p and p.has_payroll and s.gross is not None and p.gross is not None and s.gross == p.gross:
            checks.append("ABSENT_GROSS_UNCHANGED")
        if salary_month and a["_days"] and not paid:
            checks.append("NO_PROCESSED_PAYROLL")
        if paid and any_attendance and not a["_days"] and not (e and e.last_working_date and e.last_working_date < start):
            checks.append("PAID_NO_ATTENDANCE")
        if paid and e and e.last_working_date and e.last_working_date < start:
            checks.append("PAID_AFTER_LEAVING")
        if a["MISSING_PUNCH"]:
            checks.append("MISSING_PUNCHES_OPEN")
        for c in checks:
            counts[c] += 1
        rows.append({
            "code": code, "name": e.name if e else None, "department": e.department if e else None,
            "category": e.category if e else None, "active": bool(e and e.is_active and e.missing_since is None),
            "last_working_date": e.last_working_date.isoformat() if e and e.last_working_date else None,
            "days_recorded": a["_days"], "attendance": {k: a[k] for k in M1_KEYS if a[k]},
            "sales_attendance": {k[6:]: v for k, v in a.items() if k.startswith("SALES_")},
            "gross": _f(s.gross) if s else None, "net_pay": _f(s.net_pay) if s else None,
            "total_deductions": _f(s.total_deductions) if s else None, "has_payroll": paid,
            "previous_gross": _f(p.gross) if p else None,
            "gross_change": round(_f(s.gross) - _f(p.gross), 2) if s and p and s.gross is not None and p.gross is not None else None,
            "checks": checks})
    return {"month": month, "from": start.isoformat(), "to": end.isoformat(), "days_in_month": (end - start).days + 1,
            "head_office_days": len(m1_days), "field_sales_days": len(m2_days),
            "salary_month": salary_month, "previous_salary_month": prev_month, "salary_months": snaps,
            "employees": rows, "checks": {k: counts[k] for k in CHECK_LABEL if counts[k]}, "check_labels": CHECK_LABEL,
            "to_check": sum(1 for r in rows if r["checks"]),
            "note": "Facts only: attendance from Modules 1 and 2, pay as processed by Pocket HRMS. No pay is calculated here."}
