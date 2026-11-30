"""Module 4 payroll tables: salary master, monthly payroll runs, employee lines, the approval trail and payslip delivery.

Visible only with VIEW_PAYROLL. Amounts are rupees (Numeric 14,2). JSON columns hold the calculation detail so a run can
be shown and re-issued exactly as it was approved, even after the salary master or the rules change.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from core.timeutils import now_utc
from database.models.base import Base, BigId, UtcDateTime

SCHEMA = "daily"
Money = Numeric(14, 2)


class PayrollEmployee(Base):
    """Salary master: one row per employee (fixed salary per the compensation structure, statutory options, bank)."""

    __tablename__ = "payroll_employee"
    __table_args__ = {"schema": SCHEMA}

    code: Mapped[str] = mapped_column(String(50), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    department: Mapped[str | None] = mapped_column(String(150))
    designation: Mapped[str | None] = mapped_column(String(150))
    category: Mapped[str | None] = mapped_column(String(100))
    cadre: Mapped[str | None] = mapped_column(String(10))
    grade: Mapped[str | None] = mapped_column(String(20))
    gender: Mapped[str | None] = mapped_column(String(20))
    location: Mapped[str | None] = mapped_column(String(100))
    date_of_joining: Mapped[date | None] = mapped_column(Date)
    date_of_leaving: Mapped[date | None] = mapped_column(Date)
    email: Mapped[str | None] = mapped_column(String(320))
    bank_name: Mapped[str | None] = mapped_column(String(100))
    bank_account: Mapped[str | None] = mapped_column(String(40))
    ifsc: Mapped[str | None] = mapped_column(String(20))
    pan: Mapped[str | None] = mapped_column(String(20))
    uan: Mapped[str | None] = mapped_column(String(20))
    pf_number: Mapped[str | None] = mapped_column(String(40))
    esi_number: Mapped[str | None] = mapped_column(String(30))
    min_wages: Mapped[float] = mapped_column(Money, nullable=False, default=0)
    ctc: Mapped[float] = mapped_column(Money, nullable=False, default=0)
    employer_nps: Mapped[float] = mapped_column(Money, nullable=False, default=0)
    employer_pf_ctc: Mapped[float] = mapped_column(Money, nullable=False, default=0)
    employer_esic_ctc: Mapped[float] = mapped_column(Money, nullable=False, default=0)
    mediclaim: Mapped[float] = mapped_column(Money, nullable=False, default=0)
    gift: Mapped[float] = mapped_column(Money, nullable=False, default=0)
    lta: Mapped[float] = mapped_column(Money, nullable=False, default=0)
    basic: Mapped[float | None] = mapped_column(Money)                  # override; None = rule
    cea: Mapped[float | None] = mapped_column(Money)                    # override; None = by cadre
    variable_percent: Mapped[float | None] = mapped_column(Numeric(7, 4))  # override; None = by category / grade
    reimbursements: Mapped[str] = mapped_column(Text, nullable=False, default="{}")   # JSON {key: monthly amount}
    pf_applicable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    pf_on_full_basic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    vpf_percent: Mapped[float] = mapped_column(Numeric(6, 2), nullable=False, default=12)
    nps_percent: Mapped[float] = mapped_column(Numeric(6, 2), nullable=False, default=0)
    nps_amount: Mapped[float | None] = mapped_column(Money)
    esic_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    mediclaim_opt_out: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    monthly_tds: Mapped[float] = mapped_column(Money, nullable=False, default=0)   # default TDS for a new month
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="MANUAL")   # SHEET | MANUAL | DEMO
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc, onupdate=now_utc)
    updated_by: Mapped[str | None] = mapped_column(String(100))


class PayrollEmployeeChange(Base):
    """History of salary-master changes ({field: [old, new]}); bank and PAN values are masked."""

    __tablename__ = "payroll_employee_change"
    __table_args__ = (Index("ix_payroll_employee_change_code", "employee_code"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    employee_code: Mapped[str] = mapped_column(String(50), nullable=False)
    action: Mapped[str] = mapped_column(String(12), nullable=False)          # NEW | UPDATED
    changes: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    actor: Mapped[str] = mapped_column(String(100), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)


class PayrollRun(Base):
    """One payroll month. DRAFT -> SUBMITTED -> APPROVED -> LOCKED (REJECTED goes back to DRAFT)."""

    __tablename__ = "payroll_run"
    __table_args__ = (UniqueConstraint("month", name="uq_payroll_run_month"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    month: Mapped[str] = mapped_column(String(7), nullable=False)             # YYYY-MM
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="DRAFT")
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    policy_approved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    policy_snapshot: Mapped[str] = mapped_column(Text, nullable=False)        # JSON PayrollPolicy used for the figures
    attendance_to: Mapped[date | None] = mapped_column(Date)                  # cut-off: attendance counted up to this day
    totals: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    notes: Mapped[str | None] = mapped_column(String(1000))
    created_by: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    calculated_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    submitted_by: Mapped[str | None] = mapped_column(String(100))
    submitted_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    approved_by: Mapped[str | None] = mapped_column(String(100))
    approved_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    locked_by: Mapped[str | None] = mapped_column(String(100))
    locked_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc, onupdate=now_utc)


class PayrollLine(Base):
    """One employee in one payroll run: days, inputs, the full calculation and the checks."""

    __tablename__ = "payroll_line"
    __table_args__ = (UniqueConstraint("run_id", "employee_code", name="uq_payroll_line_run_code"),
                      Index("ix_payroll_line_run", "run_id"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey(f"{SCHEMA}.payroll_run.id"), nullable=False)
    employee_code: Mapped[str] = mapped_column(String(50), nullable=False)
    employee_name: Mapped[str] = mapped_column(String(200), nullable=False)
    department: Mapped[str | None] = mapped_column(String(150))
    total_days: Mapped[int] = mapped_column(Integer, nullable=False)
    paid_days: Mapped[float] = mapped_column(Numeric(6, 2), nullable=False)
    lop_days: Mapped[float] = mapped_column(Numeric(6, 2), nullable=False, default=0)
    attendance: Mapped[str] = mapped_column(Text, nullable=False, default="{}")   # JSON: where the LOP days came from
    inputs: Mapped[str] = mapped_column(Text, nullable=False, default="{}")       # JSON: month inputs (TDS, variable, ...)
    master: Mapped[str] = mapped_column(Text, nullable=False, default="{}")       # JSON: salary master as used
    result: Mapped[str] = mapped_column(Text, nullable=False, default="{}")       # JSON: engine Result
    gross_earned: Mapped[float] = mapped_column(Money, nullable=False, default=0)
    reimbursement_earned: Mapped[float] = mapped_column(Money, nullable=False, default=0)
    total_deductions: Mapped[float] = mapped_column(Money, nullable=False, default=0)
    net_pay: Mapped[float] = mapped_column(Money, nullable=False, default=0)
    ctc_earned: Mapped[float] = mapped_column(Money, nullable=False, default=0)
    exceptions: Mapped[str] = mapped_column(Text, nullable=False, default="[]")   # JSON [{code, level, message}]
    updated_by: Mapped[str | None] = mapped_column(String(100))
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc, onupdate=now_utc)


class PayrollEvent(Base):
    """Approval trail of a run: created, calculated, inputs changed, submitted, approved, rejected, locked, sent."""

    __tablename__ = "payroll_event"
    __table_args__ = (Index("ix_payroll_event_run", "run_id"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String(30), nullable=False)
    actor: Mapped[str] = mapped_column(String(100), nullable=False)
    comment: Mapped[str | None] = mapped_column(String(1000))
    detail: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)


class PayslipDispatch(Base):
    """Payslip delivery to one employee for one run (PENDING | SENT | SAVED (test mode) | FAILED | SKIPPED)."""

    __tablename__ = "payslip_dispatch"
    __table_args__ = (UniqueConstraint("run_id", "employee_code", name="uq_payslip_dispatch_run_code"),
                      Index("ix_payslip_dispatch_run", "run_id"), {"schema": SCHEMA})

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(Integer, nullable=False)
    employee_code: Mapped[str] = mapped_column(String(50), nullable=False)
    email: Mapped[str | None] = mapped_column(String(320))
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="PENDING")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(String(500))
    pdf_sha256: Mapped[str | None] = mapped_column(String(64))
    outbox_file: Mapped[str | None] = mapped_column(String(500))
    sent_by: Mapped[str | None] = mapped_column(String(100))
    sent_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc, onupdate=now_utc)
