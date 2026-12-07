"""Registry of every data source and data-quality rule (blueprint 8.1, 8.2), synced into the database at init-db.

A new source is one entry here, one parser, one mapping to curated tables, and tests. Landing, batch log, DQ, lineage,
the stale-source alert and the Sync Centre list then work for it without more code.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models.platform import Company, DqRule, IngestSource

COMPANY = ("APIS", "APIS India Limited")


@dataclass(frozen=True)
class Source:
    name: str
    kind: str                      # API_POLL FILE_UPLOAD INBOX MANUAL_ENTRY WEBHOOK DEVICE
    title: str
    owner: str
    schedule: str | None
    target: str
    personal_data: bool = True
    retention_days: int | None = 395          # raw API versions: 13 months after last seen (decision D5)
    stale_after_hours: int | None = None
    parser_version: str = "1"


SOURCES: tuple[Source, ...] = (
    Source("POCKET_EMPLOYEES", "API_POLL", "Pocket HRMS Get Employee Master", "HR-IT", "about hourly",
           "hr.pocket_employee, hr.pocket_change", stale_after_hours=26),
    Source("POCKET_ATTENDANCE", "API_POLL", "Pocket HRMS Get Attendance API (punches, hours)", "HR-IT",
           "every 15 min 07:00-22:00 IST", "attendance.pocket_attendance", stale_after_hours=26),
    Source("POCKET_DAY_STATUS", "API_POLL", "Pocket HRMS Get Attendance (day status, leave, OD, WFH)", "HR-IT",
           "every 15 min with punches", "attendance.pocket_day_status", stale_after_hours=26),
    Source("POCKET_HOLIDAYS", "API_POLL", "Pocket HRMS Get Holidays", "HR-IT", "daily", "ref.pocket_holiday",
           personal_data=False, stale_after_hours=72),
    Source("POCKET_LOOKUPS", "API_POLL", "Pocket HRMS Get Categories / Get Combo Values", "HR-IT", "with the master",
           "ref.pocket_lookup", personal_data=False),
    Source("POCKET_REPORTING_LINES", "API_POLL", "Pocket HRMS Get Employee Data (reporting lines)", "HR-IT",
           "with the master", "hr.pocket_reporting_line"),
    Source("POCKET_SALARY", "API_POLL", "Pocket HRMS Get Salary (latest)", "Payroll", "on demand",
           "payroll.pocket_salary"),
    Source("M1_FILES", "FILE_UPLOAD", "Module 1 Head Office files (Attendance Summary, Permission, On Duty)", "HR",
           "daily", "attendance.day_upload, attendance.employee_day", retention_days=None),
    Source("M1_PERMISSION_ENTRY", "MANUAL_ENTRY", "Module 1 permissions typed by HR", "HR", "as typed",
           "attendance.permission_entry", retention_days=None),
    Source("M1_ROUTING", "MANUAL_ENTRY", "Module 1 routing master (HR Excel import and edits)", "HR", "as changed",
           "hr.employee", retention_days=None),
    Source("BIZOM_FILES", "FILE_UPLOAD", "Bizom reports 20447 / 4218 / 6472 (upload and inbox)", "Sales Ops", "daily",
           "sales.sales_day_upload, sales.sales_employee_day, sales.sales_call, sales.sales_location",
           retention_days=None),
    Source("BIZOM_HISTORY", "FILE_UPLOAD", "Bizom multi-day Attendance report (backfill)", "Sales Ops", "occasional",
           "sales.sales_history_day", retention_days=None),
    Source("HR_HOLIDAY_PDF", "FILE_UPLOAD", "HR holiday list (PDF, by state)", "HR", "yearly", "ref.pocket_holiday",
           personal_data=False, retention_days=None),
    Source("PAYROLL_SHEETS", "FILE_UPLOAD", "Module 4 salary sheets", "Payroll", "monthly", "payroll.*",
           retention_days=None),
    Source("SETTINGS", "MANUAL_ENTRY", "Application settings", "HR", "as changed", "ref.app_setting",
           personal_data=False, retention_days=None),
)


@dataclass(frozen=True)
class Rule:
    code: str
    title: str
    description: str
    severity: str
    entity: str


RULES: tuple[Rule, ...] = (
    Rule("SAME_PERSON", "Possible duplicate person",
         "Two active employee records with the same canonical name and joining date. HR links or deactivates one in "
         "Pocket HRMS; never merged automatically.", "WARN", "employee"),
    Rule("PLACEHOLDER", "Placeholder or test record active as staff",
         "An active record whose name looks like an admin / test / candidate entry. HR confirms; excluded from "
         "headcount only after that.", "WARN", "employee"),
    Rule("SPELLING", "One value spelt several ways",
         "A location, department or HOD spelt more than one way (case, spaces, punctuation). Counted as one; HR "
         "corrects the spelling in Pocket HRMS.", "INFO", "value"),
    Rule("LOOK_ALIKE", "Look-alike spelling",
         "Two values of the same field (department, location, HOD) that differ by one or two letters. Reported only; "
         "a value alias is added once HR approves.", "INFO", "value"),
    Rule("UNKNOWN_CODE", "Code not in the employee master",
         "An attendance, day-status or Bizom row for a code Pocket HRMS does not list. Kept with is_matched = false.",
         "WARN", "code"),
    Rule("PARTIAL_ANSWER", "Partial answer from an API",
         "A sync returned fewer than half of the rows it returned last time; nobody is marked missing.", "ERROR",
         "batch"),
    Rule("OUT_BEFORE_IN", "Out punch before in punch",
         "After the night-shift rule, the out time is still before the in time, or the day is longer than 20 hours.",
         "WARN", "punch"),
    Rule("STALE_SOURCE", "Source not updated",
         "No successful batch from an active source within its expected interval.", "ERROR", "source"),
    Rule("DUPLICATE_FILE", "Same file uploaded again",
         "An uploaded file has the same SHA-256 as an earlier one.", "INFO", "batch"),
)


def sync(session: Session) -> dict:
    """Insert or update the registry rows (never deletes: a source removed from code is set inactive)."""
    added = updated = 0
    if session.scalar(select(Company).where(Company.code == COMPANY[0])) is None:
        session.add(Company(code=COMPANY[0], name=COMPANY[1]))
        added += 1
    have = {s.name: s for s in session.scalars(select(IngestSource))}
    for src in SOURCES:
        values = dict(kind=src.kind, title=src.title, owner=src.owner, schedule=src.schedule, target=src.target,
                      personal_data=src.personal_data, retention_days=src.retention_days,
                      stale_after_hours=src.stale_after_hours, parser_version=src.parser_version, active=True)
        row = have.pop(src.name, None)
        if row is None:
            session.add(IngestSource(name=src.name, **values))
            added += 1
        elif any(getattr(row, k) != v for k, v in values.items()):
            for k, v in values.items():
                setattr(row, k, v)
            updated += 1
    for row in have.values():
        if row.active:
            row.active = False
            updated += 1
    rules = {r.code: r for r in session.scalars(select(DqRule))}
    for rule in RULES:
        values = dict(title=rule.title, description=rule.description, severity=rule.severity, entity=rule.entity,
                      active=True)
        row = rules.pop(rule.code, None)
        if row is None:
            session.add(DqRule(code=rule.code, **values))
            added += 1
        elif any(getattr(row, k) != v for k, v in values.items()):
            for k, v in values.items():
                setattr(row, k, v)
            updated += 1
    session.flush()
    return {"added": added, "updated": updated}
