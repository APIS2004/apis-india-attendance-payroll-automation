"""Payroll runs: prepare a month, calculate every employee, record the checks, and move the run through approval.

    DRAFT ──submit──> SUBMITTED ──approve──> APPROVED ──lock──> LOCKED (final: payslips can be shared)
      ^                   │                      │
      └──────reject───────┴──────────────────────┘

Only a DRAFT run can be recalculated or have its inputs changed. The approver must not be the person who submitted the
run (maker-checker, when the policy asks for it and users sign in), and must be one of the policy's approvers when the
policy names any. Every step is written to payroll_event.
"""

from __future__ import annotations

import calendar
import io
import json
from collections import Counter
from datetime import date, timedelta

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from core.timeutils import now_utc
from database.models.payroll import PayrollEmployee, PayrollEvent, PayrollLine, PayrollRun
from payroll.attendance import month_attendance
from payroll.engine import MonthInputs, calculate
from payroll.master import engine_master, mask, to_dict
from payroll.policy import REIMBURSEMENTS, PayrollPolicy, get_policy
from payroll.sheet_import import open_workbook
from payroll.xlsx import append_safe

STATUSES = ("DRAFT", "SUBMITTED", "APPROVED", "LOCKED")
INPUT_KEYS = ("paid_days_override", "lop_adjustment", "variable_pay", "arrear", "tds", "loan", "advance",
              "other_deductions", "remarks")
NUMERIC_INPUTS = tuple(k for k in INPUT_KEYS if k not in ("remarks", "paid_days_override"))
CHECK_LABELS = {
    "NO_CTC": "No CTC in the salary master",
    "NEGATIVE_NET": "Net pay is negative",
    "NO_ATTENDANCE": "No attendance recorded this month (paid in full)",
    "MISSING_PUNCH": "Missing punches this month (regularise before the cut-off)",
    "JOINED_IN_MONTH": "Joined during the month (days before joining are not paid)",
    "LEFT_IN_MONTH": "Leaves during the month (days after leaving are not paid)",
    "NO_EMAIL": "No email address: the payslip cannot be sent",
    "NO_BANK": "Bank account or IFSC missing",
    "NO_PAN": "PAN missing",
    "NET_CHANGE": "Net pay changed a lot against the previous month",
    "ESIC_FLAG": "ESIC flag in the salary master differs from the ESIC rule",
    "PAID_DAYS_OVERRIDDEN": "Paid days entered by hand",
}


class RunError(ValueError):
    status_code = 409


class ApprovalError(RunError):
    status_code = 403


def month_bounds(month: str) -> tuple[date, date]:
    y, m = (int(x) for x in month.split("-"))
    if not 1 <= m <= 12 or not 2000 <= y <= 2100:
        raise RunError(f"Not a valid month: {month}")
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def month_name(month: str) -> str:
    start, _ = month_bounds(month)
    return start.strftime("%B %Y")


def _event(session: Session, run: PayrollRun, action: str, actor: str, comment: str | None = None, detail=None) -> None:
    session.add(PayrollEvent(run_id=run.id, action=action, actor=actor, comment=(comment or None) and comment[:1000],
                             detail=json.dumps(detail, default=str) if detail is not None else None))


def _num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def clean_inputs(body: dict) -> dict:
    out: dict = {}
    for k in INPUT_KEYS:
        if k not in body:
            continue
        v = body[k]
        if k == "remarks":
            out[k] = (str(v).strip()[:300] or None) if v is not None else None
        elif k == "paid_days_override":
            out[k] = None if v in (None, "") else float(v)
            if out[k] is not None and not 0 <= out[k] <= 31:
                raise RunError("Paid days must be between 0 and 31")
        else:
            out[k] = _num(v)
            if k != "arrear" and out[k] < 0:
                raise RunError(f"{k} cannot be negative")
    return out


def get_run(session: Session, run_id: int) -> PayrollRun:
    run = session.get(PayrollRun, run_id)
    if run is None:
        raise RunError("No such payroll run")
    return run


def run_policy(run: PayrollRun) -> PayrollPolicy:
    return PayrollPolicy.model_validate(json.loads(run.policy_snapshot))


def create_run(session: Session, month: str, actor: str) -> PayrollRun:
    month_bounds(month)
    if session.scalar(select(PayrollRun).where(PayrollRun.month == month)):
        raise RunError(f"A payroll run for {month} already exists")
    policy = get_policy(session)
    run = PayrollRun(month=month, status="DRAFT", policy_version=policy.version, policy_approved=policy.approved,
                     policy_snapshot=policy.model_dump_json(), created_by=actor, totals="{}")
    session.add(run)
    session.flush()
    _event(session, run, "CREATED", actor)
    calculate_run(session, run, actor)
    return run


def _require(run: PayrollRun, *statuses: str) -> None:
    if run.status not in statuses:
        raise RunError(f"The {run.month} run is {run.status}; this needs {' or '.join(statuses)}.")


def calculate_run(session: Session, run: PayrollRun, actor: str) -> dict:
    """(Re)calculate every employee of a DRAFT run with the CURRENT policy and salary master. Month inputs typed in
    earlier (TDS, variable, arrears, paid-day overrides, ...) are kept."""
    _require(run, "DRAFT")
    policy = get_policy(session)
    run.policy_snapshot, run.policy_version, run.policy_approved = policy.model_dump_json(), policy.version, policy.approved
    start, end = month_bounds(run.month)
    cutoff = end if not policy.policy.cutoff_day else min(end, start.replace(day=min(policy.policy.cutoff_day, end.day)))
    run.attendance_to = cutoff
    attendance, att_days = month_attendance(session, start, cutoff, policy.policy.lop)
    prev_start = (start - timedelta(days=1)).replace(day=1)
    prev_run = session.scalar(select(PayrollRun).where(PayrollRun.month == prev_start.strftime("%Y-%m")))
    prev_net = {code: float(net) for code, net in session.execute(
        select(PayrollLine.employee_code, PayrollLine.net_pay).where(PayrollLine.run_id == prev_run.id))} if prev_run else {}

    employees = [e for e in session.scalars(select(PayrollEmployee).order_by(PayrollEmployee.code))
                 if (e.date_of_joining is None or e.date_of_joining <= end)
                 and (e.date_of_leaving is None or e.date_of_leaving >= start)
                 and (e.is_active or (e.date_of_leaving and e.date_of_leaving >= start))]
    existing = {ln.employee_code: ln for ln in session.scalars(select(PayrollLine).where(PayrollLine.run_id == run.id))}
    keep = {e.code for e in employees}
    removed = [c for c in existing if c not in keep]
    if removed:
        session.execute(delete(PayrollLine).where(PayrollLine.run_id == run.id, PayrollLine.employee_code.in_(removed)))
    any_attendance = bool(att_days["head_office_days"] or att_days["field_sales_days"])
    total_days = (end - start).days + 1

    for e in employees:
        md = to_dict(e, reveal=True)
        line = existing.get(e.code)
        inputs = json.loads(line.inputs) if line else {"tds": float(e.monthly_tds or 0)}
        a = attendance.get(e.code)
        checks: list[dict] = []

        def flag(code: str, level: str = "WARN", extra: str | None = None):
            checks.append({"code": code, "level": level, "message": CHECK_LABELS[code] + (f" ({extra})" if extra else "")})

        not_employed = 0
        if e.date_of_joining and start < e.date_of_joining <= end:
            not_employed += (e.date_of_joining - start).days
            flag("JOINED_IN_MONTH", "INFO", e.date_of_joining.strftime("%d-%b-%Y"))
        if e.date_of_leaving and start <= e.date_of_leaving < end:
            not_employed += (end - e.date_of_leaving).days
            flag("LEFT_IN_MONTH", "INFO", e.date_of_leaving.strftime("%d-%b-%Y"))
        lop = a.lop_days if a else 0.0
        lop_adj = _num(inputs.get("lop_adjustment"))
        paid = total_days - not_employed - lop - lop_adj
        override = inputs.get("paid_days_override")
        if override is not None:
            paid = float(override)
            flag("PAID_DAYS_OVERRIDDEN", "INFO", f"{paid:g} days")
        paid = max(0.0, min(float(total_days), paid))

        result = calculate(engine_master(md), MonthInputs(
            month_start=start, month_end=end, paid_days=paid, variable_pay=_num(inputs.get("variable_pay")),
            arrear=_num(inputs.get("arrear")), tds=_num(inputs.get("tds")), loan=_num(inputs.get("loan")),
            advance=_num(inputs.get("advance")), other_deductions=_num(inputs.get("other_deductions"))), policy)

        if not e.ctc:
            flag("NO_CTC", "ERROR")
        if result.net_pay < 0:
            flag("NEGATIVE_NET", "ERROR")
        if any_attendance and not a and override is None:
            flag("NO_ATTENDANCE")
        if a and a.missing_punch:
            flag("MISSING_PUNCH", "WARN", f"{a.missing_punch} day(s)")
        if not e.email:
            flag("NO_EMAIL")
        if not e.bank_account or not e.ifsc:
            flag("NO_BANK")
        if not e.pan:
            flag("NO_PAN")
        if e.code in prev_net and prev_net[e.code] and policy.policy.net_change_alert_percent:
            change = (result.net_pay - prev_net[e.code]) / prev_net[e.code] * 100
            if abs(change) >= policy.policy.net_change_alert_percent:
                flag("NET_CHANGE", "WARN", f"{change:+.0f}% against {prev_run.month}")
        if bool(e.esic_flag) != result.esic_applicable:
            flag("ESIC_FLAG", "INFO", "rule applies ESIC" if result.esic_applicable else "rule does not apply ESIC")

        if line is None:
            line = PayrollLine(run_id=run.id, employee_code=e.code)
            session.add(line)
        line.employee_name, line.department = e.name, e.department
        line.total_days, line.paid_days, line.lop_days = total_days, paid, round(total_days - paid, 2)
        line.attendance = json.dumps({**(a.as_dict() if a else {"recorded_days": 0, "lop_days": 0}),
                                      "not_employed_days": not_employed, "lop_adjustment": lop_adj,
                                      "attendance_to": cutoff.isoformat()})
        line.inputs = json.dumps(inputs)
        md_store = {k: v for k, v in md.items() if k not in ("updated_by", "updated_at")}
        line.master = json.dumps(md_store, default=str)
        line.result = json.dumps(result.as_dict())
        line.gross_earned, line.reimbursement_earned = result.gross_earned, result.reimbursement_earned
        line.total_deductions, line.net_pay, line.ctc_earned = result.total_deductions, result.net_pay, result.ctc_earned
        line.exceptions = json.dumps(checks)
        line.updated_by = actor
    session.flush()

    in_master = set(session.scalars(select(PayrollEmployee.code)))
    unmatched = sorted(c for c in attendance if c not in in_master)
    run.totals = json.dumps(_totals(session, run) | {"attendance_days": att_days, "attendance_without_salary_master":
                                                      unmatched[:200], "attendance_without_salary_master_count": len(unmatched),
                                                      "removed": removed})
    run.calculated_at = now_utc()
    _event(session, run, "CALCULATED", actor, detail={"employees": len(employees), "policy_version": policy.version,
                                                      "attendance_to": cutoff.isoformat()})
    session.flush()
    return json.loads(run.totals)


def _totals(session: Session, run: PayrollRun) -> dict:
    lines = list(session.scalars(select(PayrollLine).where(PayrollLine.run_id == run.id)))
    t = Counter()
    checks = Counter()
    levels = Counter()
    for ln in lines:
        r = json.loads(ln.result)
        t["gross_earned"] += float(ln.gross_earned)
        t["reimbursement_earned"] += float(ln.reimbursement_earned)
        t["total_deductions"] += float(ln.total_deductions)
        t["net_pay"] += float(ln.net_pay)
        t["ctc_earned"] += float(ln.ctc_earned)
        t["lop_days"] += float(ln.lop_days)
        for k, v in r["deductions"].items():
            t["ded_" + k] += v
        t["meal_voucher"] += r["meal_voucher_deduction"]
        t["employer_pf"] += r["employer"]["pf"]
        t["employer_esic"] += r["employer"]["esic"]
        for c in json.loads(ln.exceptions):
            checks[c["code"]] += 1
            levels[c["level"]] += 1
    return {"employees": len(lines), "amounts": {k: round(v, 2) for k, v in t.items()}, "checks": dict(checks),
            "levels": dict(levels), "errors": levels["ERROR"]}


def update_inputs(session: Session, run: PayrollRun, code: str, body: dict, actor: str) -> PayrollLine:
    _require(run, "DRAFT")
    line = session.scalar(select(PayrollLine).where(PayrollLine.run_id == run.id, PayrollLine.employee_code == code.upper()))
    if line is None:
        raise RunError(f"{code} is not in the {run.month} run")
    old = json.loads(line.inputs)
    new = {**old, **clean_inputs(body)}
    line.inputs = json.dumps(new)
    _event(session, run, "INPUTS_CHANGED", actor, detail={"code": line.employee_code,
                                                          "changes": {k: [old.get(k), new.get(k)] for k in new
                                                                      if old.get(k) != new.get(k)}})
    calculate_run(session, run, actor)
    return line


def read_inputs_workbook(content: bytes, password: str | None) -> dict[str, dict]:
    """Month inputs from a workbook: an 'Employee Code' column and any of the input columns (see INPUT_HEADERS)."""
    import re

    headers = {"employee code": "code", "emp code": "code", "code": "code", "paid days": "paid_days_override",
               "lop adjustment": "lop_adjustment", "variable": "variable_pay", "variable pay": "variable_pay",
               "arrear": "arrear", "arrear extra": "arrear", "tds": "tds", "loan": "loan", "loan amount": "loan",
               "advance": "advance", "sal advance": "advance", "other deductions": "other_deductions", "remarks": "remarks"}
    ws = open_workbook(content, password).worksheets[0]
    head = [re.sub(r"[^a-z0-9]+", " ", str(c.value or "").lower()).strip() for c in ws[1]]
    cols = {i: headers[h] for i, h in enumerate(head) if h in headers}
    if "code" not in cols.values():
        raise RunError("The first row must have an 'Employee Code' column.")
    out: dict[str, dict] = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        vals = {cols[i]: v for i, v in enumerate(row) if i in cols}
        code = str(vals.pop("code") or "").strip().upper()
        if code:
            out[code] = {k: v for k, v in vals.items() if v not in (None, "")}
    return out


def import_inputs(session: Session, run: PayrollRun, rows: dict[str, dict], actor: str, source: str) -> dict:
    """Apply month inputs for many employees at once (from the salary sheet or an inputs workbook), then recalculate."""
    _require(run, "DRAFT")
    lines = {ln.employee_code: ln for ln in session.scalars(select(PayrollLine).where(PayrollLine.run_id == run.id))}
    applied, unknown, errors = 0, [], []
    for code, vals in rows.items():
        ln = lines.get(code.upper())
        if ln is None:
            unknown.append(code)
            continue
        try:
            new = clean_inputs(vals)
        except RunError as exc:
            errors.append(f"{code}: {exc}")
            continue
        ln.inputs = json.dumps({**json.loads(ln.inputs), **new})
        applied += 1
    _event(session, run, "INPUTS_IMPORTED", actor, detail={"source": source, "applied": applied, "unknown": unknown[:50]})
    calculate_run(session, run, actor)
    return {"applied": applied, "not_in_run": unknown, "errors": errors}


def sheet_month_inputs(month_rows: dict[str, dict]) -> dict[str, dict]:
    """Month inputs from the salary sheet: paid days become a paid-days override (the sheet is HR's record of the month)."""
    out = {}
    for code, m in month_rows.items():
        vals = {k: m.get(k) for k in ("variable_pay", "arrear", "tds", "loan", "advance", "other_deductions")}
        if m.get("paid_days") is not None:
            vals["paid_days_override"] = m["paid_days"]
        out[code] = vals
    return out


def submit(session: Session, run: PayrollRun, actor: str, comment: str | None) -> None:
    _require(run, "DRAFT")
    if not run.calculated_at:
        raise RunError("Calculate the run before submitting it")
    totals = _totals(session, run)
    if totals["errors"]:
        raise RunError(f"{totals['errors']} error(s) must be fixed before submitting (see the checks)")
    if not totals["employees"]:
        raise RunError("The run has no employees")
    run.status, run.submitted_by, run.submitted_at = "SUBMITTED", actor, now_utc()
    _event(session, run, "SUBMITTED", actor, comment)


def approve(session: Session, run: PayrollRun, actor: str, comment: str | None, maker_checker_applies: bool) -> None:
    _require(run, "SUBMITTED")
    policy = run_policy(run)
    allowed = {u.lower() for a in policy.policy.approvers for u in a.usernames}
    if allowed and actor.lower() not in allowed:
        raise ApprovalError("You are not one of the payroll approvers in the payroll policy")
    if maker_checker_applies and policy.policy.maker_checker and run.submitted_by and \
            run.submitted_by.lower() == actor.lower():
        raise ApprovalError("The run must be approved by someone other than the person who submitted it")
    run.status, run.approved_by, run.approved_at = "APPROVED", actor, now_utc()
    _event(session, run, "APPROVED", actor, comment)


def reject(session: Session, run: PayrollRun, actor: str, comment: str | None) -> None:
    _require(run, "SUBMITTED", "APPROVED")
    if not (comment or "").strip():
        raise RunError("Say why the run is sent back")
    run.status = "DRAFT"
    run.submitted_by = run.submitted_at = run.approved_by = run.approved_at = None
    _event(session, run, "REJECTED", actor, comment)


def lock(session: Session, run: PayrollRun, actor: str) -> None:
    _require(run, "APPROVED")
    run.status, run.locked_by, run.locked_at = "LOCKED", actor, now_utc()
    _event(session, run, "LOCKED", actor)


def delete_run(session: Session, run: PayrollRun, actor: str) -> None:
    _require(run, "DRAFT")
    session.execute(delete(PayrollLine).where(PayrollLine.run_id == run.id))
    _event(session, run, "DELETED", actor, detail={"month": run.month})
    session.delete(run)


# ------------------------------------------------------------------ views
def _iso(v):
    return v.isoformat() if v else None


def run_dict(run: PayrollRun) -> dict:
    return {"id": run.id, "month": run.month, "month_name": month_name(run.month), "status": run.status,
            "policy_version": run.policy_version, "policy_approved": run.policy_approved,
            "attendance_to": _iso(run.attendance_to), "totals": json.loads(run.totals or "{}"), "notes": run.notes,
            "created_by": run.created_by, "created_at": _iso(run.created_at), "calculated_at": _iso(run.calculated_at),
            "submitted_by": run.submitted_by, "submitted_at": _iso(run.submitted_at), "approved_by": run.approved_by,
            "approved_at": _iso(run.approved_at), "locked_by": run.locked_by, "locked_at": _iso(run.locked_at)}


def line_dict(ln: PayrollLine, detail: bool = False) -> dict:
    master = json.loads(ln.master)
    d = {"code": ln.employee_code, "name": ln.employee_name, "department": ln.department,
         "designation": master.get("designation"), "grade": master.get("grade"), "total_days": ln.total_days,
         "paid_days": float(ln.paid_days), "lop_days": float(ln.lop_days), "gross_earned": float(ln.gross_earned),
         "reimbursement_earned": float(ln.reimbursement_earned), "total_deductions": float(ln.total_deductions),
         "net_pay": float(ln.net_pay), "ctc_earned": float(ln.ctc_earned), "inputs": json.loads(ln.inputs),
         "checks": json.loads(ln.exceptions), "email": master.get("email")}
    if detail:
        master["bank_account"], master["pan"] = mask(master.get("bank_account")), mask(master.get("pan"))
        d.update({"attendance": json.loads(ln.attendance), "result": json.loads(ln.result), "master": master})
    return d


def events(session: Session, run_id: int) -> list[dict]:
    return [{"action": e.action, "actor": e.actor, "comment": e.comment, "at": _iso(e.occurred_at),
             "detail": json.loads(e.detail) if e.detail else None}
            for e in session.scalars(select(PayrollEvent).where(PayrollEvent.run_id == run_id).order_by(PayrollEvent.id))]


# ------------------------------------------------------------------ export
def export_workbook(session: Session, run: PayrollRun) -> bytes:
    """Salary register, bank advice, PF / ESIC / TDS statements and the summary, one workbook."""
    lines = list(session.scalars(select(PayrollLine).where(PayrollLine.run_id == run.id).order_by(PayrollLine.employee_code)))
    wb = Workbook()
    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="DDE7F3")

    def sheet(title: str, header: list[str], rows: list[list], first: bool = False):
        ws = wb.active if first else wb.create_sheet()
        ws.title = title
        ws.append(header)
        for c in ws[1]:
            c.font, c.fill = bold, head_fill
        for r in rows:
            append_safe(ws, r)
        ws.freeze_panes = "C2"
        for i, h in enumerate(header, start=1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = max(10, min(32, len(h) + 2))
        return ws

    earn_keys = [("basic", "Basic"), ("hra", "HRA"), ("cea", "CEA"), ("lta", "LTA"), ("special", "Special Allowance"),
                 ("variable", "Variable"), ("arrear", "Arrear / Extra")]
    reg_header = ["Employee Code", "Employee Name", "Department", "Designation", "Grade", "Total Days", "Paid Days",
                  "LOP Days", "CTC (monthly)", *[f"Fixed {label}" for _, label in earn_keys[:5]],
                  *[f"Earned {label}" for _, label in earn_keys], "Total Gross Earned",
                  *[label for _, label in REIMBURSEMENTS], "Total Reimbursement", "TDS", "PF Employee", "ESIC Employee",
                  "Loan", "Salary Advance", "Other Deductions", "NPS", "Total Deductions", "Salary Net Pay",
                  "Meal Voucher (issued as vouchers)", "Net Pay (bank)", "Employer PF", "Employer ESIC", "CTC (earned)",
                  "Checks"]
    reg, bank, pf, esic, tds = [], [], [], [], []
    for ln in lines:
        r = json.loads(ln.result)
        m = json.loads(ln.master)
        earned = {e["key"]: e["earned"] for e in r["earnings"]}
        reimb = {e["key"]: e["earned"] for e in r["reimbursements"]}
        d = r["deductions"]
        reg.append([ln.employee_code, ln.employee_name, ln.department, m.get("designation"), m.get("grade"), ln.total_days,
                    float(ln.paid_days), float(ln.lop_days), m.get("ctc"), *[r["fixed"][k] for k, _ in earn_keys[:5]],
                    *[earned.get(k, 0) for k, _ in earn_keys], r["gross_earned"],
                    *[reimb.get(k, 0) for k, _ in REIMBURSEMENTS], r["reimbursement_earned"], d["tds"], d["pf"], d["esic"],
                    d["loan"], d["advance"], d["other"], d["nps"], r["total_deductions"], r["net_salary"],
                    r["meal_voucher_deduction"], r["net_pay"], r["employer"]["pf"], r["employer"]["esic"], r["ctc_earned"],
                    "; ".join(c["message"] for c in json.loads(ln.exceptions) if c["level"] != "INFO")])
        bank.append([ln.employee_code, ln.employee_name, m.get("bank_name"), m.get("bank_account"), m.get("ifsc"),
                     r["net_pay"]])
        if d["pf"] or r["employer"]["pf"]:
            basic = earned.get("basic", 0)
            pf.append([ln.employee_code, ln.employee_name, m.get("uan"), r["gross_earned"], basic,
                       min(basic, r["pf_wage_ceiling"]), d["pf"], r["employer"]["pf"], float(ln.lop_days)])
        if r["esic_applicable"]:
            esic.append([ln.employee_code, ln.employee_name, m.get("esi_number"), float(ln.paid_days), r["gross_earned"],
                         d["esic"], r["employer"]["esic"]])
        if d["tds"]:
            tds.append([ln.employee_code, ln.employee_name, m.get("pan"), r["gross_earned"] + r["reimbursement_earned"],
                        d["tds"]])
    sheet("Salary register", reg_header, reg, first=True)
    sheet("Bank advice", ["Employee Code", "Employee Name", "Bank Name", "Bank Account Number", "IFSC", "Net Pay"], bank)
    sheet("PF", ["Employee Code", "Employee Name", "UAN", "Gross Wages", "EPF Wages (Basic)", "EPS / EDLI Wages (capped)",
                 "Employee PF", "Employer PF", "NCP (LOP) Days"], pf)
    sheet("ESIC", ["Employee Code", "Employee Name", "ESI No", "Paid Days", "Gross Wages", "Employee ESIC", "Employer ESIC"],
          esic)
    sheet("TDS", ["Employee Code", "Employee Name", "PAN", "Gross Paid", "TDS"], tds)
    totals = json.loads(run.totals or "{}")
    ws = sheet("Summary", ["Item", "Value"], [["Month", month_name(run.month)], ["Status", run.status],
                                              ["Policy version", run.policy_version],
                                              ["Policy approved by APIS", "Yes" if run.policy_approved else "NO - DRAFT"],
                                              ["Employees", totals.get("employees", 0)],
                                              *[[k.replace("_", " ").title(), v] for k, v in totals.get("amounts", {}).items()],
                                              ["Approved by", run.approved_by], ["Locked by", run.locked_by]])
    ws.freeze_panes = None
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
