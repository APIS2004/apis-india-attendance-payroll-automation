"""query_data: the HR Assistant answers data questions with a read-only SQL SELECT, so counts, totals and lists are
computed exactly by the database instead of being estimated by the model from pages of JSON.

Safety, in layers:
  * the connection is opened read-only by SQLite itself (URI mode=ro): no write can happen whatever the SQL says;
  * a SQLite authorizer checks EVERY table and column the statement touches against the signed-in user's permissions
    (payroll only with VIEW_PAYROLL, users / audit only with ADMIN_USERS) and a column deny list (password hashes,
    bank account, PAN, IFSC, UAN, PF / ESI numbers, email bodies); anything else - PRAGMA, ATTACH, functions that
    write - is refused;
  * one statement, SELECT / WITH only; at most MAX_ROWS rows and a few seconds of work.
On PostgreSQL the same rules hold through different means (run_postgres): a READ ONLY transaction with a statement
timeout; the plan (EXPLAIN VERBOSE) lists every table and column the statement reads, which are checked against the same
permission map and deny list; functions that read files or run other SQL are refused. From Phase 3 the query also runs
as a read-only database role under row-level security (docs/architecture/DATABASE_BLUEPRINT.md 9.2).
"""

from __future__ import annotations

import re
import sqlite3
import time
from pathlib import Path

MAX_ROWS = 200
MAX_CHARS = 4000
TIME_LIMIT_S = 4.0
READONLY_ROLE = "apis_readonly"      # PostgreSQL: created by the install script, granted in migration 0033

# table -> permission needed to read it (None: any user of the assistant, who has VIEW_INSIGHTS)
TABLES: dict[str, str | None] = {
    **{t: None for t in (
        "day_upload", "employee_day", "employee", "employee_change", "email_log", "mail_item", "mail_recipient",
        "job_run", "monthly_summary", "permission_entry", "permission_day_status",
        "pocket_employee", "pocket_attendance", "pocket_day_status", "pocket_holiday", "pocket_reporting_line",
        "pocket_lookup", "pocket_change", "pocket_sync_run",
        "sales_employee", "sales_employee_day", "sales_day_upload", "sales_mail_item", "sales_case", "sales_day_score",
        "sales_history_day", "sales_job_run", "sales_call", "sales_outlet", "sales_device", "sales_photo",
        "sales_photo_pair", "sales_location")},
    **{t: "VIEW_PAYROLL" for t in (
        "pocket_salary", "payroll_employee", "payroll_employee_change", "payroll_run", "payroll_line", "payroll_event",
        "payslip_dispatch")},
    **{t: "ADMIN_USERS" for t in (
        "user_activity_log", "app_user", "user_role", "app_role", "role_permission", "permission", "page_view_daily")},
    "app_setting": "MANAGE_SETTINGS",
}
DENY_COLUMNS = {"password_hash", "session_version", "bank_account", "ifsc", "pan", "uan", "pf_number", "esi_number",
                "content", "raw_hash", "sha256", "pdf_sha256", "phash"}

SQLITE_HEADER = "SQLite. Dates are 'YYYY-MM-DD' text; date-times ISO text (UTC). Booleans 0/1. Codes upper case (e.g. 'HO0034')."
POSTGRES_HEADER = ("PostgreSQL. Dates are DATE ('2026-11-28'); date-times TIMESTAMPTZ (UTC). Booleans true / false "
                   "(write is_current, not is_current = 1; count with COUNT(*) FILTER (WHERE ...)). Clock times are "
                   "'HH:MM' text. Codes upper case (e.g. 'HO0034').")
SCHEMA = SQLITE_HEADER + """

Head Office / Plant attendance (Module 1, one row per person per processed day):
  day_upload(upload_id, report_date, is_current, employees, data_source) - use is_current = 1 (older versions are kept)
  employee_day(upload_id -> day_upload, employee_code, employee_name, category, department, hod_name, team,
    reporting_manager, designation, shift_name, in_time, out_time, work_minutes, status, leave_type, day_portion,
    late_minutes, early_minutes, flags, permission, on_duty)
    status: PRESENT ABSENT LEAVE HALF_DAY ON_DUTY WFH MISSING_PUNCH WEEK_OFF HOLIDAY NOT_TRACKED ; flags: comma list e.g. LATE,LEFT_EARLY
  employee(code, name, department, hod_name, hod_email, team_lead_email, reporting_manager, status ACTIVE/LEFT) - HO routing master
  mail_item(report_date, recipient_name, role, to_addrs, subject, status, sent_at) ; email_log(scope, recipients, subject, status, sent_at)
  job_run(job, target, trigger, status, error, started_at, finished_at) ; monthly_summary(month, attendance_pct, status)
Pocket HRMS (all staff):
  pocket_employee(code, name, category 'Head Office'/'Plant'/'Sales'/'AONE', department, designation, grade, location,
    city, state, hod_name, emp_status, is_active, date_of_joining, resignation_date, last_working_date, work_email)
  pocket_reporting_line(employee_code, manager_code, manager_name)
  pocket_attendance(employee_code, attendance_date, in_time, out_time, total_working_hrs, late_time, early_time, punch_state)
  pocket_day_status(employee_code, attendance_date, status, planned_shift, apply_type, apply_status)
  pocket_holiday(year, location, holiday_date, name, is_optional) ; pocket_sync_run(sync_type, status, started_at, error_kind)
Field Sales (Module 2, Bizom):
  sales_day_upload(report_date, is_current, people) ; sales_employee_day(upload_id -> sales_day_upload, code, name,
    designation, zone, manager_name, zonal_name, hod_name, status, leave_type, attendance_time, market_minutes, km,
    calls, productive_calls, order_value, flags, geo_flags)
  sales_employee(code, name, designation, zone, hq, channel, manager_name, manager_email, asm_name, zonal_name, hod_name, status)
  sales_case(code, day, status, reason) ; sales_day_score(code, day, risk, reasons) ; sales_job_run(job, status, started_at)
Payroll (only if allowed): pocket_salary(employee_code, fetch_month, net_pay, gross, total_deductions);
  payroll_run(id, month, status, totals) ; payroll_line(run_id, employee_code, paid_days, lop_days, gross_earned, net_pay)
Admin (only if allowed): user_activity_log(occurred_at, username, action, outcome) ; page_view_daily(day, slug, role, views)"""


class QueryError(ValueError):
    """Told to the model (it can correct its SQL), never raised to the browser."""


def _authorizer(permissions: frozenset[str]):
    allowed = {t for t, perm in TABLES.items() if perm is None or perm in permissions}

    def check(action, arg1, arg2, dbname, source):
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ:
            table, column = (arg1 or "").lower(), (arg2 or "").lower()
            if table not in allowed or column in DENY_COLUMNS:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        if action in (sqlite3.SQLITE_FUNCTION, getattr(sqlite3, "SQLITE_RECURSIVE", 33)):
            return sqlite3.SQLITE_OK                       # functions (read-only in SQLite) and WITH RECURSIVE
        return sqlite3.SQLITE_DENY                         # PRAGMA, ATTACH, writes, temp tables, anything else

    return check


def _cell(v) -> str:
    if v is None:
        return ""
    s = str(v).replace("\t", " ").replace("\n", " ")
    return s if len(s) <= 120 else s[:120] + "..."


def run(db_path: Path, sql: str, permissions: frozenset[str]) -> str:
    """The rows as tab-separated text (header first), or a QueryError the model can act on."""
    text = (sql or "").strip().rstrip(";").strip()
    if not re.match(r"(?is)^(select|with)\b", text):
        raise QueryError("Only one SELECT (or WITH ... SELECT) statement is allowed.")
    if ";" in text:
        raise QueryError("Only one statement is allowed.")
    conn = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True, timeout=5)
    try:
        deadline = time.monotonic() + TIME_LIMIT_S
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 20000)
        conn.set_authorizer(_authorizer(permissions))
        try:
            cur = conn.execute(text)
            rows = cur.fetchmany(MAX_ROWS + 1)
        except sqlite3.DatabaseError as exc:
            msg = str(exc)
            if "not authorized" in msg or "prohibited" in msg:
                raise QueryError("Not allowed: the query touches a table or column this user may not read "
                                 "(or a protected column such as bank account / PAN). Leave it out.") from None
            if "interrupted" in msg:
                raise QueryError(f"The query took longer than {TIME_LIMIT_S:.0f} s: filter by date or code.") from None
            raise QueryError(f"SQL error: {msg}") from None
        cols = [d[0] for d in cur.description or []]
    finally:
        conn.close()
    more = len(rows) > MAX_ROWS
    rows = rows[:MAX_ROWS]
    lines = ["\t".join(cols)] + ["\t".join(_cell(v) for v in r) for r in rows]
    out = "\n".join(lines)
    note = ""
    if more:
        note = f"\n[more than {MAX_ROWS} rows: use COUNT / GROUP BY or a narrower filter]"
    if len(out) > MAX_CHARS:
        out = out[:MAX_CHARS]
        note += "\n[cut: select fewer columns or aggregate]"
    return f"{len(rows)} row(s)\n{out}{note}" if rows else "0 rows"


QUERY_TOOL = {"type": "function", "function": {
    "name": "query_data",
    "description": "Run ONE read-only SQL SELECT on the HR database and get exact rows back. Best for counts, "
                   "totals, lists and comparisons. Use the schema in the instructions; aggregate with COUNT/SUM/GROUP BY "
                   "instead of fetching many rows.",
    "parameters": {"type": "object", "properties": {
        "sql": {"type": "string", "description": "a single SELECT statement"}},
        "required": ["sql"]}}}


# ----------------------------------------------------------------------------- PostgreSQL
# Functions that read server files, run other SQL or change settings: refused whatever the plan says.
_BLOCKED = re.compile(r"(?i)\b(pg_\w+|lo_\w+|dblink\w*|current_setting|set_config|query_to_xml\w*|table_to_xml\w*|"
                      r"cursor_to_xml\w*|schema_to_xml\w*|database_to_xml\w*|ts_stat|copy|pg_catalog|"
                      r"information_schema)\b")


def schema_text(backend: str) -> str:
    if backend == "sqlite":
        return SCHEMA
    body = SCHEMA[len(SQLITE_HEADER):].replace("is_current = 1", "is_current")   # booleans are true / false there
    return POSTGRES_HEADER + body


def _plan_relations(node: dict, out: set[tuple[str, str]]) -> None:
    if "Relation Name" in node:
        out.add((node.get("Schema", ""), node["Relation Name"]))
    for child in node.get("Plans", []) or []:
        _plan_relations(child, out)


# Plan fields that hold names, not expressions (a denied word in an index name must not count).
_PLAN_NAME_KEYS = {"Node Type", "Relation Name", "Schema", "Alias", "Index Name", "CTE Name", "Subplan Name",
                   "Parent Relationship", "Join Type", "Strategy", "Partial Mode", "Scan Direction", "Operation"}


def _plan_expressions(node, out: list[str]) -> None:
    """Every expression string in the plan (Output, Filter, Sort Key, conditions ...)."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k not in _PLAN_NAME_KEYS:
                _plan_expressions(v, out)
    elif isinstance(node, list):
        for v in node:
            _plan_expressions(v, out)
    elif isinstance(node, str):
        out.append(node)


def _denied_column(plan) -> bool:
    # VERBOSE writes "t.col" when the query has several tables but a bare "col" when it has one: match the word.
    exprs: list[str] = []
    _plan_expressions(plan, exprs)
    return any(re.search(rf"(?<![\w$]){re.escape(c)}(?![\w$])", e) for e in exprs for c in DENY_COLUMNS)


def run_postgres(engine, sql: str, permissions: frozenset[str]) -> str:
    """Same contract as run(), on the PostgreSQL profile."""
    import json as _json

    from sqlalchemy import text as _text

    from database.connection import DOMAIN_SCHEMAS

    q = (sql or "").strip().rstrip(";").strip()
    if not re.match(r"(?is)^(select|with)\b", q):
        raise QueryError("Only one SELECT (or WITH ... SELECT) statement is allowed.")
    if ";" in q:
        raise QueryError("Only one statement is allowed.")
    if _BLOCKED.search(q):
        raise QueryError("Not allowed: system functions and catalogues cannot be used. Query the HR tables only.")
    allowed = {t for t, perm in TABLES.items() if perm is None or perm in permissions}
    with engine.connect() as conn:
        with conn.begin():
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            conn.exec_driver_sql(f"SET LOCAL statement_timeout = {int(TIME_LIMIT_S * 1000)}")
            conn.exec_driver_sql("SET LOCAL search_path TO " + ", ".join(f'"{s}"' for s in DOMAIN_SCHEMAS))
            try:
                plan = conn.execute(_text("EXPLAIN (VERBOSE, FORMAT JSON) " + q)).scalar()
            except Exception as exc:                            # syntax error, unknown table or column
                raise QueryError(f"SQL error: {str(getattr(exc, 'orig', exc)).splitlines()[0]}") from None
            plan = plan if isinstance(plan, list) else _json.loads(plan)
            rels: set[tuple[str, str]] = set()
            _plan_relations(plan[0]["Plan"], rels)
            bad_table = any(schema not in DOMAIN_SCHEMAS or name not in allowed for schema, name in rels)
            bad_column = _denied_column(plan)
            if bad_table or bad_column:
                raise QueryError("Not allowed: the query touches a table or column this user may not read "
                                 "(or a protected column such as bank account / PAN). Leave it out.")
            if conn.execute(_text("SELECT pg_has_role(current_user, oid, 'MEMBER') FROM pg_roles WHERE rolname = :r"),
                            {"r": READONLY_ROLE}).scalar():
                # second wall (migration 0033): column grants without the protected columns, and row-level security
                # on payroll / access tables keyed on this user's permissions
                conn.execute(_text("SELECT set_config('app.permissions', :p, true)"), {"p": ",".join(sorted(permissions))})
                conn.exec_driver_sql(f"SET LOCAL ROLE {READONLY_ROLE}")
            try:
                result = conn.execute(_text(q))
                rows = result.fetchmany(MAX_ROWS + 1)
                cols = list(result.keys())
            except Exception as exc:
                msg = str(getattr(exc, "orig", exc)).splitlines()[0]
                if "statement timeout" in msg:
                    raise QueryError(f"The query took longer than {TIME_LIMIT_S:.0f} s: filter by date or code.") from None
                raise QueryError(f"SQL error: {msg}") from None
    more = len(rows) > MAX_ROWS
    rows = rows[:MAX_ROWS]
    out = "\n".join(["\t".join(cols)] + ["\t".join(_cell(v) for v in r) for r in rows])
    note = f"\n[more than {MAX_ROWS} rows: use COUNT / GROUP BY or a narrower filter]" if more else ""
    if len(out) > MAX_CHARS:
        out = out[:MAX_CHARS]
        note += "\n[cut: select fewer columns or aggregate]"
    return f"{len(rows)} row(s)\n{out}{note}" if rows else "0 rows"


def runner(settings, engine, permissions: frozenset[str]):
    """The query_data function for the active database, or None when it cannot be offered."""
    if settings.database.backend == "sqlite" and settings.database.path:
        path = settings.database.path
        return lambda sql: run(path, sql, permissions)
    if settings.database.backend == "postgresql" and engine is not None:
        return lambda sql: run_postgres(engine, sql, permissions)
    return None
