"""APISIQ fixed tools (blueprint 10.3): the common questions answered by one tested query each, so the numbers never
depend on SQL the model wrote. The model picks a tool and its arguments; the figures come from here.

    TOOL_SPECS                       OpenAI-style function definitions (Groq and Ollama take the same shape)
    runner(engine, permissions)      -> call(name, args) -> text, or raises ToolError

Each tool checks the user's permissions itself (payroll figures need VIEW_PAYROLL). Answers are plain text tables,
capped like query_data's. Names of people are not returned by the counting tools.
"""

from __future__ import annotations

import ast
import operator
from collections.abc import Callable
from datetime import date, timedelta

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from core.timeutils import today_ist
from database.connection import session_scope
from database.models.platform import DqIssue, DqRule, IngestBatch
from database.models.staff import PocketAttendance, PocketDayStatus, PocketEmployee, PocketSalary

MAX_LINES = 60


class ToolError(Exception):
    pass


def _fn(name: str, description: str, properties: dict, required: tuple[str, ...] = ()) -> dict:
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": list(required)}}}


_DATE = {"type": "string", "description": "YYYY-MM-DD (IST). Omit for today."}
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
}


def call(session: Session, permissions: frozenset[str], name: str, args: dict) -> str:
    fn = TOOLS.get(name)
    if fn is None:
        raise ToolError(f"unknown tool {name}")
    return fn(session, permissions, args if isinstance(args, dict) else {})


def runner(engine: Engine, permissions: frozenset[str]) -> Callable[[str, dict], str]:
    """call(name, args) in its own short read session (tools run in a worker thread)."""
    def run(name: str, args: dict) -> str:
        with session_scope(engine) as s:
            return call(s, permissions, name, args)
    return run
