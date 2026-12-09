"""Workforce360 (Release 1, first cut): the plant's daily working-hours sheet, the workforce it names, and HR's label map.

Built only on the data APIS has today (docs/workforce360/README.md):
  * wf_import_batch   each upload of the daily working-hours sheet ("Daily Incentive Data"), with its checks summary
  * wf_hours_entry    one sheet row: a person on a date with shift text, shift / extra / total hours, remark and flags
  * wf_worker         the workforce master: one row per employee number seen, with its own Workforce ID; on-roll when
                      the number is found in Pocket HRMS, otherwise NOT_IN_POCKET until HR confirms the employment type
  * wf_label_map      HR's standard name for each department / designation spelling in the sheet ("QUALITY" = "Quality")

Rows are never deleted: a newer upload for the same dates marks the older rows is_current = false.
Departments and designations are mapped when read, so a label HR corrects applies to every month at once.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from core.timeutils import now_utc
from database.models.base import Base, BigId, UtcDateTime

Hours = Numeric(6, 2)


class WfImportBatch(Base):
    __tablename__ = "wf_import_batch"
    __table_args__ = (Index("ix_wf_import_batch_sha", "file_sha256"), {"schema": "hr"})

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(30), nullable=False, default="DAILY_HOURS")
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    period_from: Mapped[date | None] = mapped_column(Date)
    period_to: Mapped[date | None] = mapped_column(Date)
    rows_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_flagged: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_replaced: Mapped[int] = mapped_column(Integer, nullable=False, default=0)   # older current rows it replaced
    workers: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="{}")         # JSON: checks per flag
    imported_by: Mapped[str] = mapped_column(String(100), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)


class WfWorker(Base):
    __tablename__ = "wf_worker"
    __table_args__ = (Index("ix_wf_worker_type", "employment_type"), {"schema": "hr"})

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    workforce_id: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)     # WF-000001
    source_id: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)        # employee number in the sheet
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    employment_type: Mapped[str] = mapped_column(String(20), nullable=False)               # ON_ROLL / NOT_IN_POCKET
    pocket_code: Mapped[str | None] = mapped_column(String(50))                            # matched Pocket HRMS code
    department_raw: Mapped[str | None] = mapped_column(String(150))                        # latest seen
    designation_raw: Mapped[str | None] = mapped_column(String(150))
    first_seen: Mapped[date | None] = mapped_column(Date)
    last_seen: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    source_system: Mapped[str] = mapped_column(String(40), nullable=False, default="DAILY_HOURS_SHEET")
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc, onupdate=now_utc)


class WfHoursEntry(Base):
    __tablename__ = "wf_hours_entry"
    __table_args__ = (
        Index("ix_wf_hours_entry_date", "work_date", "is_current"),
        Index("ix_wf_hours_entry_source", "source_id"),
        {"schema": "hr"},
    )

    id: Mapped[int] = mapped_column(BigId, primary_key=True, autoincrement=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("hr.wf_import_batch.id"), nullable=False)
    row_no: Mapped[int] = mapped_column(Integer, nullable=False)                           # sheet row number
    work_date: Mapped[date] = mapped_column(Date, nullable=False)
    worker_id: Mapped[int | None] = mapped_column(ForeignKey("hr.wf_worker.id"))
    source_id: Mapped[str | None] = mapped_column(String(50))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    department_raw: Mapped[str | None] = mapped_column(String(150))
    designation_raw: Mapped[str | None] = mapped_column(String(150))
    shift_text: Mapped[str | None] = mapped_column(String(120))
    shift_start: Mapped[str | None] = mapped_column(String(5))                             # HH:MM, when readable
    shift_end: Mapped[str | None] = mapped_column(String(5))
    shift_span: Mapped[float | None] = mapped_column(Hours)                                # hours from the shift text
    shift_hours: Mapped[float | None] = mapped_column(Hours)
    extra_hours: Mapped[float | None] = mapped_column(Hours)
    total_hours: Mapped[float | None] = mapped_column(Hours)                               # as reported
    total_raw: Mapped[str | None] = mapped_column(String(40))                              # when not a number
    remark: Mapped[str | None] = mapped_column(String(200))
    flags: Mapped[str] = mapped_column(String(200), nullable=False, default="")            # comma list
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class WfLabelMap(Base):
    __tablename__ = "wf_label_map"
    __table_args__ = {"schema": "hr"}

    kind: Mapped[str] = mapped_column(String(20), primary_key=True)                        # DEPARTMENT / DESIGNATION
    raw: Mapped[str] = mapped_column(String(150), primary_key=True)                        # upper case, single spaces
    label: Mapped[str] = mapped_column(String(150), nullable=False)                        # standard name shown
    confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)        # HR has checked it
    updated_by: Mapped[str | None] = mapped_column(String(100))
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False, default=now_utc, onupdate=now_utc)
