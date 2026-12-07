"""Tables for Pocket HRMS Staff & Employee Management (isolated from daily/sales workflow tables)."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from core.timeutils import now_utc
from database.models.base import Base, BigId, UtcDateTime



class PocketEmployee(Base):
    """Synchronized employee master sourced from Pocket HRMS GetEmployeeMasterfiltered."""

    __tablename__ = "pocket_employee"
    __table_args__ = (
        Index("ix_pocket_employee_status", "emp_status"),
        Index("ix_pocket_employee_dept", "department"),
        Index("ix_pocket_employee_loc", "location"),
        Index("ix_pocket_employee_hod", "hod_name"),
        {"schema": "hr"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    first_name: Mapped[str | None] = mapped_column(String(150))
    middle_name: Mapped[str | None] = mapped_column(String(100))
    last_name: Mapped[str | None] = mapped_column(String(100))
    company: Mapped[str | None] = mapped_column(String(150))
    category: Mapped[str | None] = mapped_column(String(100))
    department: Mapped[str | None] = mapped_column(String(150))
    designation: Mapped[str | None] = mapped_column(String(150))
    grade: Mapped[str | None] = mapped_column(String(80))
    branch: Mapped[str | None] = mapped_column(String(100))
    location: Mapped[str | None] = mapped_column(String(200))
    city: Mapped[str | None] = mapped_column(String(100))
    state: Mapped[str | None] = mapped_column(String(100))
    cost_centre: Mapped[str | None] = mapped_column(String(150))
    hod_name: Mapped[str | None] = mapped_column(String(200))
    emp_status: Mapped[str] = mapped_column(String(40), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    date_of_joining: Mapped[date | None] = mapped_column(Date)
    confirmation_date: Mapped[date | None] = mapped_column(Date)
    resignation_date: Mapped[date | None] = mapped_column(Date)
    last_working_date: Mapped[date | None] = mapped_column(Date)
    missing_since: Mapped[date | None] = mapped_column(Date)   # absent from Pocket HRMS since this day (never deleted)
    work_email: Mapped[str | None] = mapped_column(String(320))
    raw_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    synced_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc, onupdate=now_utc)


class PocketAttendance(Base):
    """Synchronized daily attendance punch/hours records from Pocket HRMS GetAttendanceAPI."""

    __tablename__ = "pocket_attendance"
    __table_args__ = (
        UniqueConstraint("employee_code", "attendance_date", name="uq_pocket_att_code_date"),
        Index("ix_pocket_att_date", "attendance_date"),
        Index("ix_pocket_att_code", "employee_code"),
        {"schema": "attendance"},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    employee_code: Mapped[str] = mapped_column(String(50), nullable=False)
    employee_name: Mapped[str | None] = mapped_column(String(200))
    designation: Mapped[str | None] = mapped_column(String(150))
    grade: Mapped[str | None] = mapped_column(String(80))
    attendance_date: Mapped[date] = mapped_column(Date, nullable=False)
    in_time: Mapped[str | None] = mapped_column(String(16))
    out_time: Mapped[str | None] = mapped_column(String(16))
    in_raw: Mapped[str | None] = mapped_column(String(32))
    out_raw: Mapped[str | None] = mapped_column(String(32))
    early_time: Mapped[str | None] = mapped_column(String(16))
    late_time: Mapped[str | None] = mapped_column(String(16))
    total_working_hrs: Mapped[str | None] = mapped_column(String(16))
    ot_hours: Mapped[str | None] = mapped_column(String(16))
    normal_working_hours: Mapped[str | None] = mapped_column(String(16))
    normal_working_hours_woho: Mapped[str | None] = mapped_column(String(16))
    punch_state: Mapped[str] = mapped_column(String(32), nullable=False)
    # full timestamps (UTC) from attendance_date + the IST clock times; an out time before the in time is the next day
    # (night shift). in_time / out_time stay as received. Migration 0032.
    in_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    out_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    is_matched: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    synced_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)


class PocketSyncRun(Base):
    """Synchronization audit log and latest status/timestamp for Pocket HRMS API syncs."""

    __tablename__ = "pocket_sync_run"
    __table_args__ = (
        Index("ix_pocket_sync_started", "started_at"),
        {"schema": "ops"},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    sync_type: Mapped[str] = mapped_column(String(30), nullable=False)  # EMPLOYEES | ATTENDANCE | FULL
    target_from: Mapped[date | None] = mapped_column(Date)
    target_to: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), nullable=False)     # RUNNING | SUCCESS | FAILED
    records_fetched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_inserted: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_unchanged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicates_skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    partial_skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unmatched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_kind: Mapped[str | None] = mapped_column(String(40))
    error_message: Mapped[str | None] = mapped_column(String(500))
    triggered_by: Mapped[str] = mapped_column(String(100), nullable=False)
    started_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    details: Mapped[str | None] = mapped_column(Text)          # JSON: duplicate codes, missing count, warnings (codes only)


class PocketChange(Base):
    """History of what Pocket HRMS changed: one row per new / changed / missing / returned employee or changed punch day.
    Values are kept as {field: [old, new]} so nothing a sync overwrites is lost."""

    __tablename__ = "pocket_change"
    __table_args__ = (
        Index("ix_pocket_change_code", "entity", "employee_code"),
        Index("ix_pocket_change_occurred", "occurred_at"),
        {"schema": "hr"},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    entity: Mapped[str] = mapped_column(String(12), nullable=False)          # EMPLOYEE | ATTENDANCE
    employee_code: Mapped[str] = mapped_column(String(50), nullable=False)
    day: Mapped[date | None] = mapped_column(Date)
    action: Mapped[str] = mapped_column(String(12), nullable=False)          # NEW | UPDATED | MISSING | RETURNED
    changes: Mapped[str | None] = mapped_column(Text)
    run_id: Mapped[int | None] = mapped_column(BigId)
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)


class PocketDayStatus(Base):
    """Day status from Pocket HRMS GetAttendance (phase P11): status, planned shift, punches, reporting manager and the
    day's leave / OD / WFH application. One row per employee code and date; a later sync updates the row and the old
    values go to pocket_change (entity DAY_STATUS). Location, coordinates, device id and leave balance are never stored."""

    __tablename__ = "pocket_day_status"
    __table_args__ = (
        UniqueConstraint("employee_code", "attendance_date", name="uq_pocket_day_status_code_date"),
        Index("ix_pocket_day_status_date", "attendance_date"),
        Index("ix_pocket_day_status_rm", "reporting_manager_code"),
        {"schema": "attendance"},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    employee_code: Mapped[str] = mapped_column(String(50), nullable=False)
    attendance_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str | None] = mapped_column(String(80))
    planned_shift: Mapped[str | None] = mapped_column(String(120))
    shift_time: Mapped[str | None] = mapped_column(String(40))
    shift_start: Mapped[str | None] = mapped_column(String(5))
    shift_end: Mapped[str | None] = mapped_column(String(5))
    in_time: Mapped[str | None] = mapped_column(String(5))
    out_time: Mapped[str | None] = mapped_column(String(5))
    total_working_hrs: Mapped[str | None] = mapped_column(String(16))
    reporting_manager_code: Mapped[str | None] = mapped_column(String(50))
    reporting_manager_name: Mapped[str | None] = mapped_column(String(200))
    apply_type: Mapped[str | None] = mapped_column(String(80))
    apply_date: Mapped[date | None] = mapped_column(Date)
    apply_status: Mapped[str | None] = mapped_column(String(30))
    accepted_date: Mapped[date | None] = mapped_column(Date)
    accepted_manager_code: Mapped[str | None] = mapped_column(String(50))
    accepted_manager_name: Mapped[str | None] = mapped_column(String(200))
    total_working_days: Mapped[str | None] = mapped_column(String(16))
    is_matched: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    synced_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)


class PocketHoliday(Base):
    """Holiday calendar from Pocket HRMS GetHolidays (phase P11), by year and location. A holiday no longer returned for its
    year keeps its row with missing_since set (never deleted)."""

    __tablename__ = "pocket_holiday"
    __table_args__ = (
        UniqueConstraint("location", "holiday_date", name="uq_pocket_holiday_loc_date"),
        Index("ix_pocket_holiday_year", "year"),
        {"schema": "ref"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    location: Mapped[str] = mapped_column(String(200), nullable=False)
    holiday_date: Mapped[date] = mapped_column(Date, nullable=False)
    name: Mapped[str | None] = mapped_column(String(200))
    is_optional: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    missing_since: Mapped[date | None] = mapped_column(Date)
    synced_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)


class PocketReportingLine(Base):
    """Reporting manager from the Pocket HRMS employee master (phase P12: Get Employee Data, field POCKETREPORTINGMANAGER
    by default). One row per employee code; the value is kept as Pocket HRMS returns it, resolved to a name when it is
    an employee code."""

    __tablename__ = "pocket_reporting_line"
    __table_args__ = ({"schema": "hr"},)

    employee_code: Mapped[str] = mapped_column(String(50), primary_key=True)
    manager_raw: Mapped[str | None] = mapped_column(String(200))
    manager_code: Mapped[str | None] = mapped_column(String(50))
    manager_name: Mapped[str | None] = mapped_column(String(200))
    synced_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)


class PocketLookup(Base):
    """Official lists from Pocket HRMS (phase P12): CATEGORY from Get Categories and every dropdown field (DEPARTMENT,
    DESIGNATION, LOCATION, ...) from Get Combo Values. A value no longer returned keeps its row with missing_since."""

    __tablename__ = "pocket_lookup"
    __table_args__ = (
        UniqueConstraint("field", "name", name="uq_pocket_lookup_field_name"),
        {"schema": "ref"},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    field: Mapped[str] = mapped_column(String(60), nullable=False)
    item_id: Mapped[str | None] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    missing_since: Mapped[date | None] = mapped_column(Date)
    synced_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)


class PocketSalary(Base):
    """Latest processed salary per employee from Pocket HRMS Get Latest Salary (phase P12, Module 4 groundwork): net pay,
    gross and total deductions only - never bank, identity or slip details. One row per employee and fetch month, so a
    month's figures are not overwritten by the next. Visible only with VIEW_PAYROLL."""

    __tablename__ = "pocket_salary"
    __table_args__ = (
        UniqueConstraint("employee_code", "fetch_month", name="uq_pocket_salary_code_month"),
        Index("ix_pocket_salary_month", "fetch_month"),
        {"schema": "payroll"},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    employee_code: Mapped[str] = mapped_column(String(50), nullable=False)
    fetch_month: Mapped[str] = mapped_column(String(7), nullable=False)          # YYYY-MM when fetched
    net_pay: Mapped[float | None] = mapped_column(Numeric(14, 2))
    gross: Mapped[float | None] = mapped_column(Numeric(14, 2))
    total_deductions: Mapped[float | None] = mapped_column(Numeric(14, 2))
    has_payroll: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    fetched_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    fetched_by: Mapped[str] = mapped_column(String(100), nullable=False)
