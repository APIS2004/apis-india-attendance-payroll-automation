"""What APISIQ may read in the database, and how it learns the tables: generated from the SQLAlchemy models, so a new
column or table never goes stale in a hand-written schema.

    Full read access (decided 08-Dec-2026): every table in the models and every column, for every APISIQ user
    (Admin and HR). APISIQ still only reads: read-only connection / transaction, one SELECT, no system functions.
    TABLES          the tables grouped in the index (AREA); readable() is every model table.
    DENY_COLUMNS    empty: no column is held back.
    NEVER           empty: no table is held back.
    index_text()    one line per readable table for the system instruction (short: Groq's free tier counts tokens).
    describe(...)   the describe_tables tool: columns, types, links, notes and allowed values, for the tables asked.
"""

from __future__ import annotations

from sqlalchemy import Boolean, Date, DateTime, Float, Integer, Numeric, String, Table, Text

ANY_USER = (
    # Head Office / Plant attendance (Module 1)
    "day_upload", "employee_day", "permission_entry", "permission_day_status", "monthly_summary",
    # employees and routing
    "employee", "employee_change", "mail_recipient",
    # mail and jobs
    "mail_item", "email_log", "job_run",
    # Pocket HRMS
    "pocket_employee", "pocket_attendance", "pocket_day_status", "pocket_holiday", "pocket_reporting_line",
    "pocket_lookup", "pocket_change", "pocket_sync_run",
    # Field Sales (Module 2)
    "sales_employee", "sales_employee_day", "sales_day_upload", "sales_mail_item", "sales_case", "sales_day_score",
    "sales_history_day", "sales_job_run", "sales_call", "sales_outlet", "sales_device", "sales_photo",
    "sales_photo_pair", "sales_location",
    # data platform: loads, data quality, freshness
    "ingest_source", "ingest_batch", "dq_rule", "dq_issue", "data_version", "company",
    # Workforce360: plant daily working-hours sheet
    "wf_hours_entry", "wf_worker", "wf_import_batch", "wf_label_map",
)
BY_PERMISSION: dict[str, tuple[str, ...]] = {
    "VIEW_PAYROLL": ("pocket_salary", "payroll_employee", "payroll_employee_change", "payroll_run", "payroll_line",
                     "payroll_event", "payslip_dispatch"),
    "ADMIN_USERS": ("user_activity_log", "app_user", "user_role", "app_role", "role_permission", "permission",
                    "page_view_daily", "user_department_access", "latency_daily"),
    "MANAGE_SETTINGS": ("app_setting",),
}
# Platform and APISIQ tables (raw loads, change history, outbox, caches, APISIQ's own records).
PLATFORM = ("raw_record", "row_change", "outbox", "agg_cache", "answer_cache", "ai_document", "ai_chunk",
            "ai_feedback", "embedding_model", "eval_case", "eval_result", "eval_run", "model_gate", "shadow_result")
TABLES: dict[str, str | None] = {t: None for t in ANY_USER + PLATFORM + tuple(x for ts in BY_PERMISSION.values() for x in ts)}
NEVER: tuple[str, ...] = ()
DENY_COLUMNS: frozenset[str] = frozenset()

AREA = {
    "Head Office / Plant attendance": ("day_upload", "employee_day", "permission_entry", "permission_day_status",
                                       "monthly_summary"),
    "Employees and routing (HO routing master)": ("employee", "employee_change", "mail_recipient"),
    "Mail and jobs": ("mail_item", "email_log", "job_run"),
    "Pocket HRMS (all staff, synced)": ("pocket_employee", "pocket_attendance", "pocket_day_status", "pocket_holiday",
                                        "pocket_reporting_line", "pocket_lookup", "pocket_change", "pocket_sync_run"),
    "Field Sales (Bizom)": ("sales_employee", "sales_employee_day", "sales_day_upload", "sales_mail_item", "sales_case",
                            "sales_day_score", "sales_history_day", "sales_job_run", "sales_call", "sales_outlet",
                            "sales_device", "sales_photo", "sales_photo_pair", "sales_location"),
    "Workforce360 (plant daily working hours)": ("wf_hours_entry", "wf_worker", "wf_import_batch", "wf_label_map"),
    "Data loads and quality": ("ingest_source", "ingest_batch", "dq_rule", "dq_issue", "data_version", "company"),
    "Payroll": BY_PERMISSION["VIEW_PAYROLL"],
    "Administration": BY_PERMISSION["ADMIN_USERS"],
    "Settings": BY_PERMISSION["MANAGE_SETTINGS"],
    "Platform (raw loads, change history, outbox, caches, APISIQ records)": PLATFORM,
}

# One line each: what a row is. Shown in the index.
PURPOSE = {
    "day_upload": "one processed HO day (versions kept: filter is_current)",
    "employee_day": "one person on one processed HO / Plant day: status, punches, late / early, flags",
    "permission_entry": "short permissions (hours away) typed in for a day",
    "permission_day_status": "whether the day's permissions are complete",
    "monthly_summary": "HO month-end report per month",
    "employee": "HO routing master: who receives which daily email (HOD, team lead)",
    "employee_change": "history of changes to the routing master",
    "mail_recipient": "extra recipients of the daily mails",
    "mail_item": "HO daily emails per recipient per day (waiting, sent, held)",
    "email_log": "every email sent by the portal",
    "job_run": "HO scheduled / manual job runs",
    "pocket_employee": "employee master from Pocket HRMS (all staff, all categories)",
    "pocket_attendance": "punches per person per day from Pocket HRMS",
    "pocket_day_status": "day status, shift and leave / on-duty applications from Pocket HRMS",
    "pocket_holiday": "holiday calendar per location from Pocket HRMS",
    "pocket_reporting_line": "reporting manager per employee from Pocket HRMS",
    "pocket_lookup": "official lists (departments, locations, ...) from Pocket HRMS",
    "pocket_change": "what changed at each Pocket HRMS sync",
    "pocket_sync_run": "each Pocket HRMS sync run",
    "sales_employee": "Field Sales master (zone, manager, ASM, zonal, HOD)",
    "sales_employee_day": "one field person on one processed day: status, market time, km, calls, orders, flags",
    "sales_day_upload": "one processed Field Sales day (filter is_current)",
    "sales_mail_item": "Field Sales daily emails per recipient per day",
    "sales_case": "warning-sign cases needing a check",
    "sales_day_score": "risk score per person per day",
    "sales_history_day": "Field Sales attendance history per person per day",
    "sales_job_run": "Field Sales job runs",
    "sales_call": "each outlet call in a day",
    "sales_outlet": "outlets and beats",
    "sales_device": "device used per person per day",
    "sales_photo": "attendance selfie checks",
    "sales_photo_pair": "selfies that look alike",
    "sales_location": "GPS points per person per day",
    "ingest_source": "each data source and how fresh it must be",
    "ingest_batch": "each load of a data source (status, rows)",
    "dq_rule": "data-quality rules",
    "dq_issue": "data-quality issues (OPEN / RESOLVED)",
    "data_version": "version counter per data domain (changes when data changes)",
    "company": "companies",
    "wf_hours_entry": "one row of the plant's daily working-hours sheet: person, date, shift, shift / extra / total hours",
    "wf_worker": "Workforce360 master: one person per employee number (ON_ROLL if found in Pocket HRMS)",
    "wf_import_batch": "each upload of the daily working-hours sheet",
    "wf_label_map": "standard department / designation name for each spelling in the sheet",
    "pocket_salary": "processed salary per person per month from Pocket HRMS",
    "payroll_employee": "payroll salary master",
    "payroll_employee_change": "history of salary master changes",
    "payroll_run": "payroll run per month and its status",
    "payroll_line": "one person in a payroll run",
    "payroll_event": "history of a payroll run",
    "payslip_dispatch": "payslip emails per person per run",
    "user_activity_log": "audit log of user actions",
    "app_user": "portal users", "user_role": "user to role", "app_role": "roles",
    "role_permission": "role to permission", "permission": "permissions",
    "page_view_daily": "page views per day and role", "user_department_access": "department access per user",
    "latency_daily": "API response times per day",
    "app_setting": "saved settings (counting rules, email settings)",
    "raw_record": "raw source rows as loaded (payload JSON) per data source",
    "row_change": "before / after values of every changed row",
    "outbox": "queued background messages", "agg_cache": "cached computed summaries",
    "answer_cache": "cached APISIQ answers", "ai_document": "policy documents APISIQ can cite",
    "ai_chunk": "pieces of those documents", "ai_feedback": "'Wrong answer' reports",
    "embedding_model": "embedding models", "eval_case": "APISIQ test questions", "eval_result": "APISIQ test results",
    "eval_run": "APISIQ test runs", "model_gate": "local-model switch-over checks",
    "shadow_result": "local vs primary model comparisons",
}

# Column notes the model needs to write correct filters.
NOTES = {
    ("employee_day", "status"): "PRESENT ABSENT LEAVE HALF_DAY ON_DUTY WFH MISSING_PUNCH WEEK_OFF HOLIDAY NOT_TRACKED",
    ("employee_day", "flags"): "comma list, e.g. LATE,LEFT_EARLY (use LIKE '%LATE%')",
    ("employee_day", "category"): "Head Office or Plant",
    ("employee_day", "upload_id"): "join day_upload and keep is_current rows only",
    ("sales_employee_day", "upload_id"): "join sales_day_upload and keep is_current rows only",
    ("sales_employee_day", "status"): "PRESENT LATE HALF_DAY LEAVE WEEK_OFF ABSENT",
    ("sales_employee_day", "flags"): "comma list of warning codes",
    ("job_run", "job"): "DAILY MONTHLY BACKUP CLEANUP",
    ("job_run", "status"): "RUNNING SUCCESS PARTIAL FAILED SKIPPED",
    ("monthly_summary", "status"): "GENERATED ARCHIVED CLEANED",
    ("day_upload", "data_source"): "FILES or API",
    ("pocket_employee", "category"): "'Head Office' / 'Plant' / 'Sales' / 'AONE'",
    ("pocket_employee", "is_active"): "active staff: is_active and missing_since IS NULL",
    ("employee", "status"): "ACTIVE or LEFT",
    ("mail_item", "status"): "PENDING (waiting for approval) SENT SAVED FAILED HELD DISABLED DUPLICATE SUPERSEDED",
    ("sales_mail_item", "status"): "PENDING (waiting for approval) SENT SAVED FAILED HELD DISABLED DUPLICATE SUPERSEDED",
    ("dq_issue", "status"): "OPEN or RESOLVED",
    ("pocket_salary", "fetch_month"): "YYYY-MM",
    ("monthly_summary", "month"): "YYYY-MM",
    ("payroll_run", "month"): "YYYY-MM",
    ("wf_hours_entry", "is_current"): "keep is_current rows only (older uploads of the same dates are kept as history)",
    ("wf_hours_entry", "flags"): "comma list: NO_ID DUPLICATE_DAY ID_MANY_NAMES NAME_MANY_IDS TOTAL_IS_EXTRA TOTAL_MISMATCH "
                                 "HOURS_NOT_NUMBER SHIFT_UNCLEAR",
    ("wf_hours_entry", "department_raw"): "as written; standard name: join wf_label_map on kind 'DEPARTMENT' and "
                                          "raw = UPPER(department_raw)",
    ("wf_worker", "employment_type"): "ON_ROLL (found in Pocket HRMS) or NOT_IN_POCKET (not confirmed: no contract register yet)",
}

SQLITE_HEADER = ("SQLite. Dates are 'YYYY-MM-DD' text; date-times ISO text (UTC). Booleans 0/1 (is_current = 1). "
                 "Codes upper case (e.g. 'HO0034'). Names: match with LIKE and UPPER.")
POSTGRES_HEADER = ("PostgreSQL. Dates are DATE ('2026-11-28'); date-times TIMESTAMPTZ (UTC). Booleans true / false "
                   "(write is_current, not is_current = 1; count with COUNT(*) FILTER (WHERE ...)). Clock times are "
                   "'HH:MM' text. Codes upper case (e.g. 'HO0034'). Names: match with ILIKE.")


def _tables() -> dict[str, Table]:
    import database.models  # noqa: F401  (registers every model)
    from database.models.base import Base
    return {t.name: t for t in Base.metadata.tables.values()}


def readable(permissions: frozenset[str] = frozenset()) -> set[str]:
    """Every table in the models, for every APISIQ user (full read access)."""
    return set(_tables())


def _type(col) -> str:
    t = col.type
    for cls, name in ((Boolean, "bool"), (DateTime, "datetime"), (Date, "date"), (Integer, "int"),
                      (Numeric, "number"), (Float, "number"), (Text, "text"), (String, "text")):
        if isinstance(t, cls):
            return name
    return "json" if "json" in type(t).__name__.lower() else "text"


def columns(table: str) -> list[str]:
    """The readable column names of a table (protected ones left out)."""
    t = _tables().get(table)
    return [c.name for c in t.columns if c.name not in DENY_COLUMNS] if t is not None else []


def index_text(backend: str, permissions: frozenset[str]) -> str:
    """The table index for the system instruction: area, table, what a row is, its key columns."""
    allowed = readable(permissions)
    tables = _tables()
    out = [SQLITE_HEADER if backend == "sqlite" else POSTGRES_HEADER,
           "Call describe_tables for the exact columns before writing SQL on a table you have not described yet."]
    grouped = {n for names in AREA.values() for n in names}
    areas = dict(AREA)
    rest = tuple(sorted(n for n in allowed if n not in grouped))
    if rest:
        areas["Other"] = rest
    for area, names in areas.items():
        names = [n for n in names if n in allowed and n in tables]
        if not names:
            continue
        out.append(area + ":")
        for n in names:
            cols = [c for c in columns(n) if c != "id"]
            head = ", ".join(cols[:4]) + (", ..." if len(cols) > 4 else "")
            out.append(f"  {n}({head}) - {PURPOSE.get(n, '')}")
    return "\n".join(out)


def describe(names, permissions: frozenset[str], distinct=None) -> str:
    """describe_tables: the full column list of each table asked for. `distinct(table, column)` -> list of values,
    for short text columns such as status (filled by the caller from the live database)."""
    allowed = readable(permissions)
    tables = _tables()
    wanted = [str(n).strip().lower() for n in (names if isinstance(names, list) else [names]) if str(n).strip()][:6]
    if not wanted:
        return "ERROR: give one or more table names from the index"
    parts = []
    for name in wanted:
        if name not in tables or name in NEVER:
            parts.append(f"{name}: no such table")
            continue
        if name not in allowed:
            parts.append(f"{name}: this user may not read it")
            continue
        t = tables[name]
        lines = [f"{name} - {PURPOSE.get(name, '')}"]
        for c in t.columns:
            if c.name in DENY_COLUMNS:
                continue
            bits = [c.name, _type(c)]
            for fk in c.foreign_keys:
                bits.append(f"-> {fk.column.table.name}.{fk.column.name}")
            note = NOTES.get((name, c.name))
            if note:
                bits.append(f"[{note}]")
            elif distinct is not None and _type(c) == "text" and _is_code_like(c):
                values = distinct(name, c.name)
                if values:
                    bits.append("[values: " + ", ".join(values) + "]")
            lines.append("  " + " ".join(bits))
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


_CODE_LIKE = ("status", "state", "kind", "type", "category", "role", "mode", "trigger", "split", "severity", "action",
              "punch_state", "apply_status", "apply_type", "present_type", "channel", "zone", "rule", "source")


def _is_code_like(col) -> bool:
    n = col.name.lower()
    length = getattr(col.type, "length", None)
    return (n in _CODE_LIKE or n.endswith("_status") or n.endswith("_type")) and (length is None or length <= 64)


DESCRIBE_TOOL = {"type": "function", "function": {
    "name": "describe_tables",
    "description": "Columns, types, links and allowed values of up to 6 tables from the index. Call it before "
                   "writing query_data SQL on a table you have not described in this conversation.",
    "parameters": {"type": "object", "properties": {
        "tables": {"type": "array", "items": {"type": "string"}, "description": "table names, e.g. [\"employee_day\"]"}},
        "required": ["tables"]}}}
