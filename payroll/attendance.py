"""Loss-of-pay days per employee for a payroll month, from the attendance the application already holds.

Sources (the same figures as the attendance reports):
  * Head Office / Plant (Module 1): one EmployeeDay per processed day (statuses ABSENT, HALF_DAY, LEAVE + leave type, ...)
  * Field Sales (Module 2): one SalesEmployeeDay per processed day (ABSENT counts)

Days after the cut-off and days with no processed attendance are PAID and reported, never guessed as absent.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models.daily import DayUpload, EmployeeDay
from database.models.sales import SalesDayUpload, SalesEmployeeDay
from payroll.policy import LopRules


@dataclass
class AttendanceSummary:
    recorded_days: int = 0
    lop_days: float = 0.0
    statuses: Counter = field(default_factory=Counter)
    missing_punch: int = 0
    unpaid_leave: float = 0.0

    def as_dict(self) -> dict:
        return {"recorded_days": self.recorded_days, "lop_days": self.lop_days, "statuses": dict(self.statuses),
                "missing_punch": self.missing_punch, "unpaid_leave": self.unpaid_leave}


def _half(portion: str | None) -> bool:
    return "half" in (portion or "").lower() or (portion or "").strip() in ("0.5", "1/2")


def month_attendance(session: Session, start: date, end: date, lop: LopRules) -> tuple[dict[str, AttendanceSummary], dict]:
    """(per employee code, {"head_office_days": n, "field_sales_days": n}) for days start..end (end = cut-off)."""
    m1 = [u.upload_id for u in session.scalars(select(DayUpload).where(
        DayUpload.is_current.is_(True), DayUpload.report_date >= start, DayUpload.report_date <= end))]
    m2 = [u.upload_id for u in session.scalars(select(SalesDayUpload).where(
        SalesDayUpload.is_current.is_(True), SalesDayUpload.report_date >= start, SalesDayUpload.report_date <= end))]
    out: dict[str, AttendanceSummary] = defaultdict(AttendanceSummary)
    unpaid = {t.upper() for t in lop.unpaid_leave_types}
    if m1:
        for code, status, leave_type, portion in session.execute(
                select(EmployeeDay.employee_code, EmployeeDay.status, EmployeeDay.leave_type, EmployeeDay.day_portion)
                .where(EmployeeDay.upload_id.in_(m1))):
            a = out[code.strip().upper()]
            a.recorded_days += 1
            a.statuses[status] += 1
            if status == "ABSENT":
                a.lop_days += lop.absent
            elif status == "HALF_DAY":
                a.lop_days += lop.half_day
            elif status == "MISSING_PUNCH":
                a.missing_punch += 1
                a.lop_days += lop.missing_punch
            elif status == "LEAVE" and (leave_type or "").strip().upper() in unpaid:
                days = 0.5 if _half(portion) else 1.0
                a.unpaid_leave += days
                a.lop_days += days
    if m2:
        for code, status in session.execute(select(SalesEmployeeDay.code, SalesEmployeeDay.status)
                                            .where(SalesEmployeeDay.upload_id.in_(m2))):
            a = out[code.strip().upper()]
            a.recorded_days += 1
            a.statuses["SALES_" + status] += 1
            if status == "ABSENT":
                a.lop_days += lop.field_sales_absent
    return dict(out), {"head_office_days": len(m1), "field_sales_days": len(m2)}
