"""APISIQ fixed tools (blueprint 10.3): the common questions answered by one tested query each, so the numbers never
depend on SQL the model wrote. The model picks a tool and its arguments; the figures come from here.

    TOOL_SPECS                       OpenAI-style function definitions (Groq and Ollama take the same shape)
    runner(engine, permissions)      -> call(name, args) -> text, or raises ToolError

Each tool checks the user's permissions itself (payroll figures need VIEW_PAYROLL). Answers are plain text tables,
capped like query_data's. Names of people are not returned by the counting tools.
"""

from __future__ import annotations

import ast
import json
import operator
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta

from sqlalchemy import Engine, case, func, select, text
from sqlalchemy.orm import Session

from core.timeutils import today_ist
from database.models.platform import DqIssue, DqRule, IngestBatch
from database.models.staff import PocketAttendance, PocketDayStatus, PocketEmployee, PocketSalary

MAX_LINES = 60


class ToolError(Exception):
    pass


def _fn(name: str, description: str, properties: dict, required: tuple[str, ...] = ()) -> dict:
    """An optional choice also accepts "": models often send every parameter, the unused ones empty, and Groq refuses
    the whole call (HTTP 400, tool_use_failed) when "" is not one of the choices. The tools read "" as the default."""
    props = {k: ({**v, "enum": [*v["enum"], ""]} if "enum" in v and k not in required else v)
             for k, v in properties.items()}
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": props, "required": list(required)}}}


_DATE = {"type": "string", "description": "YYYY-MM-DD (IST). Omit for today."}
_LATEST = {"type": "string", "description": "YYYY-MM-DD; omit for the latest"}
_MONTH = {"type": "string", "description": "YYYY-MM"}
TOOL_SPECS: list[dict] = [
    _fn("get_headcount", "Active employees in the Pocket HRMS master, in total or grouped. Exact counts.",
        {"group_by": {"type": "string", "enum": ["none", "department", "location", "category", "state", "designation"]}}),
    _fn("get_attendance", "Punch summary for one day: how many punched in, punched out, missing out-punch, and the "
        "day statuses (leave, on duty, week off, ...). Optional: one employee code.",
        {"date": _DATE, "code": {"type": "string", "description": "employee code, e.g. HO0034"}}),
    _fn("get_leave", "Leave, on-duty and other applied day statuses between two dates, counted by type and status.",
        {"from": _DATE, "to": _DATE, "code": {"type": "string"}}),
    _fn("get_pay_summary", "Latest fetched salary totals (count, gross, deductions, net). Needs payroll access.",
        {"month": {"type": "string", "description": "YYYY-MM fetch month; omit for the latest"}}),
    _fn("get_sync_status", "When each data source last loaded, and whether it succeeded.", {}),
    _fn("get_data_issues", "Open data-quality issues counted by rule (duplicates, unknown codes, stale sources, ...).",
        {}),
    _fn("find_employee", "Name or code -> people in Pocket HRMS, HO routing and Field Sales masters.",
        {"query": {"type": "string"}}, ("query",)),
    _fn("employee_profile", "One person: masters, manager, HOD routing, latest day, month's day counts.",
        {"code": {"type": "string"}, "month": _MONTH}, ("code",)),
    _fn("ho_day", "HO / Plant daily report for one day: totals, late, grouped; list_status lists people.",
        {"date": _LATEST, "group_by": {"type": "string", "enum": ["status", "hod", "department", "category"]},
         "list_status": {"type": "string", "description": "e.g. ABSENT, LATE"}}),
    _fn("sales_day", "Field Sales day: people, calls, productive calls, orders, market time, km; grouped.",
        {"date": _LATEST, "group_by": {"type": "string", "enum": ["status", "zone", "manager", "hod"]},
         "list_status": {"type": "string"}}),
    _fn("mail_status", "Daily emails of a day by status (PENDING = waiting for approval) and those not sent.",
        {"date": _LATEST, "module": {"type": "string", "enum": ["both", "ho", "sales"]}}),
    _fn("month_end", "Month-end summaries and month-end job runs, both modules.", {"month": _MONTH}),
    _fn("routing", "Who gets a person's daily email, or the people under a HOD.",
        {"code": {"type": "string"}, "hod": {"type": "string"}}),
    _fn("data_freshness", "Latest processed day, last sync and last load per source ('as of').", {}),
    _fn("calculate", "Arithmetic on numbers you already have: + - * / ( ) and round(x, n). Use it instead of "
        "doing sums in your head.", {"expression": {"type": "string"}}, ("expression",)),
]
NAMES = frozenset(t["function"]["name"] for t in TOOL_SPECS)


def _day(raw, default: date | None = None) -> date:
    if raw in (None, ""):
        return default or today_ist()
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        raise ToolError("date must be YYYY-MM-DD") from None


def _table(header: tuple[str, ...], rows) -> str:
    rows = list(rows)
    lines = ["\t".join(header)] + ["\t".join("" if v is None else str(v) for v in r) for r in rows[:MAX_LINES]]
    more = f"\n[{len(rows) - MAX_LINES} more rows not shown]" if len(rows) > MAX_LINES else ""
    return "\n".join(lines) + more


def _active():
    return (PocketEmployee.is_active.is_(True), PocketEmployee.missing_since.is_(None))


def headcount(s: Session, perms: frozenset[str], args: dict) -> str:
    group = str(args.get("group_by") or "none")
    if group == "none":
        n = s.scalar(select(func.count()).select_from(PocketEmployee).where(*_active())) or 0
        return f"active employees\t{n}"
    col = {"department": PocketEmployee.department, "location": PocketEmployee.location,
           "category": PocketEmployee.category, "state": PocketEmployee.state,
           "designation": PocketEmployee.designation}.get(group)
    if col is None:
        raise ToolError("group_by must be none, department, location, category, state or designation")
    rows = s.execute(select(col, func.count()).where(*_active()).group_by(col)
                     .order_by(func.count().desc(), col)).all()
    rows = [(v if v not in (None, "") else "(blank)", n) for v, n in rows]
    total = sum(n for _, n in rows)
    return _table((group, "employees"), rows) + f"\nTOTAL\t{total}"


def attendance(s: Session, perms: frozenset[str], args: dict) -> str:
    day = _day(args.get("date"))
    code = (str(args.get("code") or "")).strip().upper()
    if code:
        r = s.execute(select(PocketAttendance.in_time, PocketAttendance.out_time, PocketAttendance.total_working_hrs,
                             PocketAttendance.punch_state).where(PocketAttendance.employee_code == code,
                                                                 PocketAttendance.attendance_date == day)).first()
        st = s.execute(select(PocketDayStatus.status, PocketDayStatus.apply_type, PocketDayStatus.apply_status)
                       .where(PocketDayStatus.employee_code == code, PocketDayStatus.attendance_date == day)).first()
        if r is None and st is None:
            return f"{code} on {day.isoformat()}: no punch and no day status recorded"
        return _table(("code", "date", "in", "out", "hours", "punch_state", "day_status", "applied", "apply_status"),
                      [(code, day.isoformat(), *(r or (None,) * 4), *(st or (None,) * 3))])
    states = s.execute(select(PocketAttendance.punch_state, func.count()).where(PocketAttendance.attendance_date == day)
                       .group_by(PocketAttendance.punch_state).order_by(PocketAttendance.punch_state)).all()
    statuses = [(v or "(none)", n) for v, n in s.execute(
        select(PocketDayStatus.status, func.count()).where(PocketDayStatus.attendance_date == day)
        .group_by(PocketDayStatus.status).order_by(func.count().desc(), PocketDayStatus.status)).all()]
    if not states and not statuses:
        return f"{day.isoformat()}: nothing synced for this day yet"
    return (f"date\t{day.isoformat()}\n" + _table(("punch_state", "employees"), states)
            + f"\nTOTAL\t{sum(n for _, n in states)}\n\n" + _table(("day_status", "employees"), statuses))


def leave(s: Session, perms: frozenset[str], args: dict) -> str:
    end = _day(args.get("to"))
    start = _day(args.get("from"), end - timedelta(days=30))
    if start > end or (end - start).days > 366:
        raise ToolError("from must be on or before to, at most a year apart")
    q = (select(PocketDayStatus.apply_type, PocketDayStatus.apply_status, func.count())
         .where(PocketDayStatus.attendance_date.between(start, end), PocketDayStatus.apply_type.is_not(None))
         .group_by(PocketDayStatus.apply_type, PocketDayStatus.apply_status)
         .order_by(PocketDayStatus.apply_type, PocketDayStatus.apply_status))
    code = (str(args.get("code") or "")).strip().upper()
    if code:
        q = q.where(PocketDayStatus.employee_code == code)
    rows = s.execute(q).all()
    head = f"from\t{start.isoformat()}\nto\t{end.isoformat()}" + (f"\ncode\t{code}" if code else "")
    return head + "\n" + (_table(("type", "status", "days"), rows) if rows else "no applications in this period")


def pay_summary(s: Session, perms: frozenset[str], args: dict) -> str:
    if "VIEW_PAYROLL" not in perms:
        raise ToolError("this user may not see payroll figures")
    month = str(args.get("month") or "") or s.scalar(select(func.max(PocketSalary.fetch_month)))
    if not month:
        return "no salary has been fetched from Pocket HRMS yet"
    r = s.execute(select(func.count(), func.sum(PocketSalary.gross), func.sum(PocketSalary.total_deductions),
                         func.sum(PocketSalary.net_pay)).where(PocketSalary.fetch_month == month,
                                                               PocketSalary.has_payroll.is_(True))).one()
    return _table(("fetch_month", "employees", "gross", "deductions", "net_pay"),
                  [(month, r[0], *(f"{float(v):.2f}" if v is not None else None for v in r[1:]))])


def sync_status(s: Session, perms: frozenset[str], args: dict) -> str:
    last = select(func.max(IngestBatch.id)).group_by(IngestBatch.source)
    rows = s.execute(select(IngestBatch.source, IngestBatch.status, IngestBatch.finished_at, IngestBatch.rows_seen)
                     .where(IngestBatch.id.in_(last)).order_by(IngestBatch.source)).all()
    if not rows:
        return "no loads recorded yet"
    return _table(("source", "status", "finished_at_utc", "rows"),
                  [(a, b, c.isoformat(timespec="minutes") if c else None, d) for a, b, c, d in rows])


def data_issues(s: Session, perms: frozenset[str], args: dict) -> str:
    rows = s.execute(select(DqRule.code, DqRule.title, func.count(DqIssue.id))
                     .join(DqIssue, (DqIssue.rule == DqRule.code) & (DqIssue.status == "OPEN"), isouter=True)
                     .group_by(DqRule.code, DqRule.title).order_by(DqRule.code)).all()
    return _table(("rule", "title", "open"), rows) if rows else "no data-quality rules registered yet"


# ----------------------------------------------------------------------------- all modules (Dec-2026)
LIST_CAP = 40


def _as_of(source: str, when) -> str:
    """The footer every module tool ends with: where the figures come from and how current they are."""
    if isinstance(when, datetime):
        when = when.isoformat(timespec="minutes") + " UTC"
    elif isinstance(when, date):
        when = when.isoformat()
    return f"\nsource\t{source}\nas_of\t{when or 'unknown'}"


def _like(text: str) -> str:
    return "%" + str(text).strip().upper().replace("%", "").replace("_", "") + "%"


def _ho_day(s: Session, raw) -> tuple[date | None, int | None]:
    from database.models.daily import DayUpload
    q = select(DayUpload.report_date, DayUpload.upload_id).where(DayUpload.is_current.is_(True))
    q = q.where(DayUpload.report_date == _day(raw)) if raw else q.order_by(DayUpload.report_date.desc())
    r = s.execute(q.limit(1)).first()
    return (r[0], r[1]) if r else (None, None)


def _sales_day(s: Session, raw) -> tuple[date | None, int | None]:
    from database.models.sales import SalesDayUpload
    q = select(SalesDayUpload.report_date, SalesDayUpload.upload_id).where(SalesDayUpload.is_current.is_(True))
    q = q.where(SalesDayUpload.report_date == _day(raw)) if raw else q.order_by(SalesDayUpload.report_date.desc())
    r = s.execute(q.limit(1)).first()
    return (r[0], r[1]) if r else (None, None)


def find_employee(s: Session, perms: frozenset[str], args: dict) -> str:
    from database.models.daily import Employee
    from database.models.sales import SalesEmployee
    needle = str(args.get("query") or "").strip()
    if len(needle) < 2:
        raise ToolError("give at least 2 characters of a name or code")
    pat = _like(needle)
    found: dict[str, list] = {}

    def add(code, name, where, detail, status):
        row = found.setdefault(code, [code, name, [], detail, status])
        row[2].append(where)

    for r in s.execute(select(PocketEmployee.code, PocketEmployee.name, PocketEmployee.category,
                              PocketEmployee.department, PocketEmployee.designation, PocketEmployee.location,
                              PocketEmployee.emp_status)
                       .where((func.upper(PocketEmployee.name).like(pat)) | (func.upper(PocketEmployee.code).like(pat)))
                       .order_by(PocketEmployee.name).limit(LIST_CAP)).all():
        add(r[0], r[1], "Pocket HRMS", " / ".join(str(v) for v in r[2:6] if v), r[6])
    for r in s.execute(select(Employee.code, Employee.name, Employee.department, Employee.hod_name, Employee.status)
                       .where((func.upper(Employee.name).like(pat)) | (func.upper(Employee.code).like(pat)))
                       .order_by(Employee.name).limit(LIST_CAP)).all():
        add(r[0], r[1], "HO routing", f"{r[2] or ''} / HOD {r[3] or '-'}", r[4])
    for r in s.execute(select(SalesEmployee.code, SalesEmployee.name, SalesEmployee.designation, SalesEmployee.zone,
                              SalesEmployee.status)
                       .where((func.upper(SalesEmployee.name).like(pat)) | (func.upper(SalesEmployee.code).like(pat)))
                       .order_by(SalesEmployee.name).limit(LIST_CAP)).all():
        add(r[0], r[1], "Field Sales", f"{r[2] or ''} / zone {r[3] or '-'}", r[4])
    if not found:
        return f"nobody matches {needle!r} in Pocket HRMS, the HO routing master or the Field Sales master"
    rows = [(c, n, "+".join(w), d, st) for c, n, w, d, st in sorted(found.values(), key=lambda v: (v[1], v[0]))]
    return f"{len(rows)} match(es)\n" + _table(("code", "name", "found_in", "details", "status"), rows)


def employee_profile(s: Session, perms: frozenset[str], args: dict) -> str:
    from database.models.daily import DayUpload, Employee, EmployeeDay
    from database.models.sales import SalesDayUpload, SalesEmployee, SalesEmployeeDay
    from database.models.staff import PocketReportingLine
    code = str(args.get("code") or "").strip().upper()
    if not code:
        raise ToolError("give an employee code (use find_employee for a name)")
    month = str(args.get("month") or today_ist().strftime("%Y-%m"))
    try:
        first = date.fromisoformat(month + "-01")
    except ValueError:
        raise ToolError("month must be YYYY-MM") from None
    last = (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    out: list[str] = [f"code\t{code}"]
    p = s.execute(select(PocketEmployee).where(PocketEmployee.code == code)).scalar_one_or_none()
    if p is not None:
        out.append("Pocket HRMS: " + "; ".join(f"{k} {v}" for k, v in (
            ("name", p.name), ("category", p.category), ("department", p.department), ("designation", p.designation),
            ("grade", p.grade), ("location", p.location), ("HOD", p.hod_name), ("status", p.emp_status),
            ("joined", p.date_of_joining), ("resigned", p.resignation_date), ("last day", p.last_working_date))
            if v not in (None, "")))
        mgr = s.execute(select(PocketReportingLine.manager_code, PocketReportingLine.manager_name)
                        .where(PocketReportingLine.employee_code == code)).first()
        if mgr:
            out.append(f"reporting manager: {mgr[1] or ''} ({mgr[0] or '-'})")
    e = s.execute(select(Employee).where(Employee.code == code)).scalar_one_or_none()
    if e is not None:
        out.append(f"HO routing: HOD {e.hod_name or '-'} <{e.hod_email or '-'}>; team lead {e.team_lead_email or '-'}; "
                   f"also to {e.also_to or '-'}; status {e.status}" + (f"; issue {e.routing_issue}" if e.routing_issue else ""))
    se = s.execute(select(SalesEmployee).where(SalesEmployee.code == code)).scalar_one_or_none()
    if se is not None:
        out.append(f"Field Sales: {se.designation or ''}; zone {se.zone or '-'}; HQ {se.hq or '-'}; manager "
                   f"{se.manager_name or '-'}; ASM {se.asm_name or '-'}; zonal {se.zonal_name or '-'}; status {se.status}")
    if p is None and e is None and se is None:
        return f"{code}: not found in any master (try find_employee)"
    ho = s.execute(select(DayUpload.report_date, EmployeeDay.status, EmployeeDay.in_time, EmployeeDay.out_time,
                          EmployeeDay.late_minutes, EmployeeDay.flags)
                   .join(DayUpload, DayUpload.upload_id == EmployeeDay.upload_id)
                   .where(DayUpload.is_current.is_(True), EmployeeDay.employee_code == code)
                   .order_by(DayUpload.report_date.desc()).limit(1)).first()
    if ho:
        out.append(f"latest HO day {ho[0]}: {ho[1]}, in {ho[2] or '-'}, out {ho[3] or '-'}, late {ho[4] or 0} min"
                   + (f", flags {ho[5]}" if ho[5] else ""))
    tally = s.execute(select(EmployeeDay.status, func.count()).join(DayUpload, DayUpload.upload_id == EmployeeDay.upload_id)
                      .where(DayUpload.is_current.is_(True), EmployeeDay.employee_code == code,
                             DayUpload.report_date.between(first, last))
                      .group_by(EmployeeDay.status).order_by(EmployeeDay.status)).all()
    if tally:
        out.append(f"HO days in {month}: " + ", ".join(f"{st} {n}" for st, n in tally))
    sd = s.execute(select(SalesDayUpload.report_date, SalesEmployeeDay.status, SalesEmployeeDay.attendance_time,
                          SalesEmployeeDay.market_minutes, SalesEmployeeDay.calls, SalesEmployeeDay.productive_calls)
                   .join(SalesDayUpload, SalesDayUpload.upload_id == SalesEmployeeDay.upload_id)
                   .where(SalesDayUpload.is_current.is_(True), SalesEmployeeDay.code == code)
                   .order_by(SalesDayUpload.report_date.desc()).limit(1)).first()
    if sd:
        out.append(f"latest Field Sales day {sd[0]}: {sd[1]}, attendance {sd[2] or '-'}, market {sd[3] or 0} min, "
                   f"calls {sd[4] or 0} ({sd[5] or 0} productive)")
    stally = s.execute(select(SalesEmployeeDay.status, func.count())
                       .join(SalesDayUpload, SalesDayUpload.upload_id == SalesEmployeeDay.upload_id)
                       .where(SalesDayUpload.is_current.is_(True), SalesEmployeeDay.code == code,
                              SalesDayUpload.report_date.between(first, last))
                       .group_by(SalesEmployeeDay.status).order_by(SalesEmployeeDay.status)).all()
    if stally:
        out.append(f"Field Sales days in {month}: " + ", ".join(f"{st} {n}" for st, n in stally))
    return "\n".join(out) + _as_of("masters, HO daily report, Field Sales daily report",
                                    max([d for d in (ho and ho[0], sd and sd[0]) if d], default=None))


_STATUS_RE = re.compile(r"^[A-Z_]{2,20}$")


def ho_day(s: Session, perms: frozenset[str], args: dict) -> str:
    from database.models.daily import EmployeeDay as D
    day, upload = _ho_day(s, args.get("date"))
    if upload is None:
        return f"no processed Head Office day {'for ' + str(args.get('date')) if args.get('date') else 'yet'}"
    group = str(args.get("group_by") or "status")
    col = {"status": D.status, "hod": D.hod_name, "department": D.department, "category": D.category}.get(group)
    if col is None:
        raise ToolError("group_by must be status, hod, department or category")
    present = func.sum(case((D.status.in_(("PRESENT", "ON_DUTY", "WFH", "HALF_DAY", "MISSING_PUNCH")), 1), else_=0))
    late = func.sum(case((D.flags.like("%LATE%"), 1), else_=0))
    early = func.sum(case((D.flags.like("%LEFT_EARLY%"), 1), else_=0))
    absent = func.sum(case((D.status == "ABSENT", 1), else_=0))
    if group == "status":
        rows = s.execute(select(D.status, func.count()).where(D.upload_id == upload).group_by(D.status)
                         .order_by(func.count().desc(), D.status)).all()
        body = _table(("status", "people"), rows)
    else:
        rows = s.execute(select(col, func.count(), present, absent, late, early).where(D.upload_id == upload)
                         .group_by(col).order_by(func.count().desc(), col)).all()
        body = _table((group, "people", "at_work", "absent", "late", "left_early"),
                      [(v or "(blank)", *(int(x or 0) for x in rest)) for v, *rest in rows])
    tot = s.execute(select(func.count(), present, absent, late, early).where(D.upload_id == upload)).one()
    out = (f"date\t{day}\npeople\t{tot[0]}\nat_work\t{int(tot[1] or 0)}\nabsent\t{int(tot[2] or 0)}\n"
           f"late\t{int(tot[3] or 0)}\nleft_early\t{int(tot[4] or 0)}\n(at_work = PRESENT, ON_DUTY, WFH, HALF_DAY, "
           f"MISSING_PUNCH)\n\n" + body)
    want = str(args.get("list_status") or "").strip().upper()
    if want:
        if not _STATUS_RE.match(want):
            raise ToolError("list_status must be a status such as ABSENT or LATE")
        cond = D.flags.like(f"%{want}%") if want in ("LATE", "LEFT_EARLY") else D.status == want
        people = s.execute(select(D.employee_code, D.employee_name, D.department, D.hod_name, D.in_time, D.out_time)
                           .where(D.upload_id == upload, cond).order_by(D.employee_name)).all()
        out += f"\n\n{want}: {len(people)} people\n" + _table(("code", "name", "department", "hod", "in", "out"), people)
    return out + _as_of("Head Office daily report (processed day)", day)


def sales_day(s: Session, perms: frozenset[str], args: dict) -> str:
    from database.models.sales import SalesEmployeeDay as D
    day, upload = _sales_day(s, args.get("date"))
    if upload is None:
        return f"no processed Field Sales day {'for ' + str(args.get('date')) if args.get('date') else 'yet'}"
    group = str(args.get("group_by") or "status")
    col = {"status": D.status, "zone": D.zone, "manager": D.manager_name, "hod": D.hod_name}.get(group)
    if col is None:
        raise ToolError("group_by must be status, zone, manager or hod")
    measures = (func.count(), func.coalesce(func.sum(D.calls), 0), func.coalesce(func.sum(D.productive_calls), 0),
                func.coalesce(func.sum(D.order_value), 0), func.avg(D.market_minutes), func.avg(D.km))
    # averages are rounded here, not in SQL: PostgreSQL has no round(double precision, int)
    rows = s.execute(select(col, *measures).where(D.upload_id == upload).group_by(col)
                     .order_by(func.count().desc(), col)).all()
    head = (group, "people", "calls", "productive_calls", "order_value", "avg_market_min", "avg_km")
    fmt = [(v or "(blank)", n, int(c), int(pc), round(float(ov), 2),
            None if a is None else round(float(a)), None if k is None else round(float(k), 1))
           for v, n, c, pc, ov, a, k in rows]
    tot = s.execute(select(*measures).where(D.upload_id == upload)).one()
    from database.models.sales import SalesDayUpload
    sm = json.loads(s.scalar(select(SalesDayUpload.summary).where(SalesDayUpload.upload_id == upload)) or "{}")
    # the app's own attendance figure: people on week off, holiday or not expected are left out of it, so it must not
    # be worked out again from the status counts below (06-Dec-2026, a Sunday: 96.9%, not 22 of 540)
    head_lines = (f"attendance_pct\t{sm.get('attendance_pct')}\t(the app's figure, quote it as it is)\n"
                  f"expected\t{sm.get('expected')}\nmarked\t{sm.get('marked')}\n"
                  + (f"off_day\t{sm['off_day']} (most people are on week off)\n" if sm.get("off_day") else "")
                  if "attendance_pct" in sm else "")
    out = (f"date\t{day}\n{head_lines}people\t{tot[0]}\ncalls\t{int(tot[1])}\nproductive_calls\t{int(tot[2])}\n"
           f"order_value\t{round(float(tot[3]), 2)}\n\n" + _table(head, fmt))
    want = str(args.get("list_status") or "").strip().upper()
    if want:
        if not _STATUS_RE.match(want):
            raise ToolError("list_status must be a status such as ABSENT or LATE")
        people = s.execute(select(D.code, D.name, D.zone, D.manager_name, D.attendance_time, D.calls)
                           .where(D.upload_id == upload, D.status == want).order_by(D.name)).all()
        out += f"\n\n{want}: {len(people)} people\n" + _table(("code", "name", "zone", "manager", "attendance", "calls"),
                                                               people)
    return out + _as_of("Field Sales daily report (Bizom, processed day)", day)


def mail_status(s: Session, perms: frozenset[str], args: dict) -> str:
    from database.models.daily import MailItem
    from database.models.sales import SalesMailItem
    module = str(args.get("module") or "both")
    if module not in ("both", "ho", "sales"):
        raise ToolError("module must be both, ho or sales")
    from daily import mail as m1_mail
    from sales import mail as m2_mail
    parts, waiting = [], []
    for name, M, held in (("Head Office", MailItem, (m1_mail.PENDING, m1_mail.TEST_SENT)),
                          ("Field Sales", SalesMailItem, (m2_mail.PENDING, m2_mail.TEST_SENT))):
        if (module == "ho" and M is SalesMailItem) or (module == "sales" and M is MailItem):
            continue
        # the Command Centre's "Emails waiting" count: every day, month-end mails apart (live test 09-Dec-2026:
        # 68 waiting from earlier days, while the latest day alone had none)
        n, oldest = s.execute(select(func.count(), func.min(M.report_date)).where(
            M.status.in_(held), ~M.recipient_key.like("MONTHLY:%"))).one()
        waiting.append(f"{name}\t{n}\t{oldest or '-'}")
        day =_day(args.get("date")) if args.get("date") else s.scalar(select(func.max(M.report_date)))
        if day is None:
            parts.append(f"{name}: no daily emails yet")
            continue
        live = M.status != "SUPERSEDED"
        rows = s.execute(select(M.status, func.count()).where(M.report_date == day, live).group_by(M.status)
                         .order_by(M.status)).all()
        if not rows:
            parts.append(f"{name} {day}: no daily emails for this day")
            continue
        pending = s.execute(select(M.recipient_name, M.role, M.status, M.note).where(
            M.report_date == day, live, M.status.not_in(("SENT", "SAVED", "DUPLICATE")))
            .order_by(M.status, M.recipient_name)).all()
        parts.append(f"{name} {day}\n" + _table(("status", "emails"), rows)
                     + (f"\nnot sent ({len(pending)}):\n" + _table(("recipient", "role", "status", "note"), pending)
                        if pending else "\nall sent"))
    head = ("waiting for approval, all days (the Command Centre's Emails waiting)\nmodule\twaiting\toldest_day\n"
            + "\n".join(waiting) + "\n\nlatest day by status\n")
    return head + "\n\n".join(parts) + _as_of("daily email plan (PENDING = waiting for approval)", today_ist())


def month_end(s: Session, perms: frozenset[str], args: dict) -> str:
    from database.models.daily import JobRun, MonthlySummary
    from database.models.sales import SalesJobRun
    month = str(args.get("month") or "")
    q = select(MonthlySummary.month, MonthlySummary.days, MonthlySummary.employees, MonthlySummary.attendance_pct,
               MonthlySummary.status, MonthlySummary.generated_at).order_by(MonthlySummary.month.desc())
    if month:
        q = q.where(MonthlySummary.month == month)
    rows = [(m, d, e, p, st, g.isoformat(timespec="minutes") if g else None) for m, d, e, p, st, g in
            s.execute(q.limit(12)).all()]
    out = "Head Office month-end\n" + (_table(("month", "days", "employees", "attendance_pct", "status",
                                                "generated_utc"), rows) if rows else "none generated" +
                                        (f" for {month}" if month else ""))
    for name, J in (("Head Office", JobRun), ("Field Sales", SalesJobRun)):
        q = select(J.target, J.status, J.trigger, J.started_at, J.error).where(J.job == "MONTHLY")
        if month:
            q = q.where(J.target == month)
        jobs = [(t, st, tr, a.isoformat(timespec="minutes") if a else None, (err or "")[:120]) for t, st, tr, a, err in
                s.execute(q.order_by(J.started_at.desc()).limit(6)).all()]
        out += f"\n\n{name} month-end job runs\n" + (_table(("month", "status", "trigger", "started_utc", "error"), jobs)
                                                      if jobs else "none")
    return out + _as_of("month-end reports and job history", today_ist())


def routing(s: Session, perms: frozenset[str], args: dict) -> str:
    from database.models.daily import Employee
    code = str(args.get("code") or "").strip().upper()
    hod = str(args.get("hod") or "").strip()
    if code:
        e = s.execute(select(Employee).where(Employee.code == code)).scalar_one_or_none()
        if e is None:
            return f"{code} is not in the HO routing master (only Head Office / Plant staff get daily emails)"
        return _table(("code", "name", "department", "hod", "hod_email", "team_lead_email", "also_to", "status",
                       "routing_issue"),
                      [(e.code, e.name, e.department, e.hod_name, e.hod_email, e.team_lead_email, e.also_to,
                        e.status, e.routing_issue)]) + _as_of("HO routing master", e.updated_at)
    if len(hod) < 2:
        raise ToolError("give a code or part of a HOD's name")
    rows = s.execute(select(Employee.hod_name, Employee.hod_email, func.count())
                     .where(func.upper(Employee.hod_name).like(_like(hod)), Employee.status == "ACTIVE")
                     .group_by(Employee.hod_name, Employee.hod_email).order_by(Employee.hod_name)).all()
    if not rows:
        return f"no active HO employee has a HOD matching {hod!r}"
    people = s.execute(select(Employee.code, Employee.name, Employee.department, Employee.team_lead_email)
                       .where(func.upper(Employee.hod_name).like(_like(hod)), Employee.status == "ACTIVE")
                       .order_by(Employee.name)).all()
    return (_table(("hod", "hod_email", "active_people"), rows) + "\n\n"
            + _table(("code", "name", "department", "team_lead_email"), people) + _as_of("HO routing master", today_ist()))


def freshness(s: Session, perms: frozenset[str], args: dict) -> str:
    from database.models.staff import PocketSyncRun
    ho, _ = _ho_day(s, None)
    sd, _ = _sales_day(s, None)
    rows = [("Head Office daily report", "latest processed day", ho), ("Field Sales daily report",
                                                                        "latest processed day", sd)]
    for t, at in s.execute(select(PocketSyncRun.sync_type, func.max(PocketSyncRun.finished_at))
                           .where(PocketSyncRun.status == "SUCCESS").group_by(PocketSyncRun.sync_type)
                           .order_by(PocketSyncRun.sync_type)).all():
        rows.append((f"Pocket HRMS {t}", "last successful sync (UTC)", at.isoformat(timespec="minutes") if at else None))
    latest = s.scalar(select(func.max(PocketAttendance.attendance_date)))
    rows.append(("Pocket HRMS punches", "latest day with punches", latest))
    last = select(func.max(IngestBatch.id)).group_by(IngestBatch.source)
    for src_, st, at in s.execute(select(IngestBatch.source, IngestBatch.status, IngestBatch.finished_at)
                                  .where(IngestBatch.id.in_(last)).order_by(IngestBatch.source)).all():
        rows.append((f"load {src_}", f"last load ({st}, UTC)", at.isoformat(timespec="minutes") if at else None))
    return _table(("source", "what", "as_of"), rows) + f"\nchecked_on\t{today_ist()}"


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.USub: operator.neg, ast.UAdd: operator.pos, ast.Mod: operator.mod}


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.left), _eval(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "round"
            and not node.keywords and 1 <= len(node.args) <= 2):
        return round(*(_eval(a) for a in node.args))
    raise ToolError("only numbers, + - * / % ( ) and round(x, n) are allowed")


def calculate(s: Session | None, perms: frozenset[str], args: dict) -> str:
    expr = str(args.get("expression") or "").replace(",", "")
    if not expr or len(expr) > 300:
        raise ToolError("give an expression of at most 300 characters")
    try:
        value = _eval(ast.parse(expr, mode="eval"))
    except ZeroDivisionError:
        raise ToolError("division by zero") from None
    except SyntaxError:
        raise ToolError("not a valid expression") from None
    return f"{expr} = {round(value, 6) if isinstance(value, float) else value}"


TOOLS: dict[str, Callable[[Session, frozenset[str], dict], str]] = {
    "get_headcount": headcount, "get_attendance": attendance, "get_leave": leave, "get_pay_summary": pay_summary,
    "get_sync_status": sync_status, "get_data_issues": data_issues, "calculate": calculate,
    "find_employee": find_employee, "employee_profile": employee_profile, "ho_day": ho_day, "sales_day": sales_day,
    "mail_status": mail_status, "month_end": month_end, "routing": routing, "data_freshness": freshness,
}


def call(session: Session, permissions: frozenset[str], name: str, args: dict) -> str:
    fn = TOOLS.get(name)
    if fn is None:
        raise ToolError(f"unknown tool {name}")
    return fn(session, permissions, args if isinstance(args, dict) else {})


def runner(engine: Engine, permissions: frozenset[str]) -> Callable[[str, dict], str]:
    """call(name, args) in its own short read-only session (tools run in a worker thread). The transaction is never
    committed (rolled back at the end) and on PostgreSQL it is READ ONLY, so a tool cannot change data."""
    def run(name: str, args: dict) -> str:
        with Session(engine) as s:
            try:
                if engine.dialect.name == "postgresql":
                    s.execute(text("SET TRANSACTION READ ONLY"))
                return call(s, permissions, name, args)
            finally:
                s.rollback()
    return run
