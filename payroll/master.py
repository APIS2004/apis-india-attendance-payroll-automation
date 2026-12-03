"""Salary master: read, change (with history), import from the HO salary sheet, and the employee details workbook
(email, gender, bank, PAN, UAN, ESI number) that the salary sheet does not carry.

Bank account and PAN are personal data: the change history keeps only the last four characters, and lists show them masked.
"""

from __future__ import annotations

import io
import json
import re
from datetime import date, datetime

from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models.payroll import PayrollEmployee, PayrollEmployeeChange
from payroll.engine import Master
from payroll.policy import REIMBURSEMENT_KEYS, PayrollPolicy
from payroll.sheet_import import SheetError, master_fields, open_workbook, read_salary_sheet
from payroll.xlsx import append_safe

MONEY = ("min_wages", "ctc", "employer_nps", "employer_pf_ctc", "employer_esic_ctc", "mediclaim", "gift", "lta",
         "monthly_tds")
OPTIONAL_MONEY = ("basic", "cea", "nps_amount")
TEXT = ("name", "department", "designation", "category", "cadre", "grade", "gender", "location", "email", "bank_name",
        "bank_account", "ifsc", "pan", "uan", "pf_number", "esi_number")
FLAGS = ("pf_applicable", "pf_on_full_basic", "esic_flag", "mediclaim_opt_out", "is_active")
PERCENT = ("vpf_percent", "nps_percent")
DATES = ("date_of_joining", "date_of_leaving")
SENSITIVE = ("bank_account", "pan")
EDITABLE = TEXT + MONEY + OPTIONAL_MONEY + FLAGS + PERCENT + DATES + ("variable_percent", "reimbursements")
_EMAIL = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_PAN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
_IFSC = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")


def mask(value: str | None) -> str | None:
    if not value:
        return value
    return "*" * max(0, len(value) - 4) + value[-4:]


def _f(v) -> float | None:
    return float(v) if v is not None else None


def to_dict(e: PayrollEmployee, reveal: bool = False) -> dict:
    d = {"code": e.code}
    for k in TEXT:
        d[k] = getattr(e, k)
    for k in MONEY + PERCENT:
        d[k] = _f(getattr(e, k)) or 0.0
    for k in OPTIONAL_MONEY + ("variable_percent",):
        d[k] = _f(getattr(e, k))
    for k in FLAGS:
        d[k] = bool(getattr(e, k))
    for k in DATES:
        v = getattr(e, k)
        d[k] = v.isoformat() if v else None
    d["reimbursements"] = json.loads(e.reimbursements or "{}")
    d["source"] = e.source
    d["updated_by"] = e.updated_by
    d["updated_at"] = e.updated_at.isoformat() if e.updated_at else None
    if not reveal:
        for k in SENSITIVE:
            d[k] = mask(d[k])
    return d


def engine_master(e: PayrollEmployee | dict) -> Master:
    d = e if isinstance(e, dict) else to_dict(e, reveal=True)
    return Master(code=d["code"], name=d.get("name") or "", category=d.get("category") or "", cadre=d.get("cadre") or "",
                  grade=d.get("grade") or "", designation=d.get("designation") or "", min_wages=d.get("min_wages") or 0,
                  ctc=d.get("ctc") or 0, employer_nps=d.get("employer_nps") or 0,
                  employer_pf_ctc=d.get("employer_pf_ctc") or 0, employer_esic_ctc=d.get("employer_esic_ctc") or 0,
                  mediclaim=d.get("mediclaim") or 0, gift=d.get("gift") or 0, lta=d.get("lta") or 0, basic=d.get("basic"),
                  cea=d.get("cea"), variable_percent=d.get("variable_percent"),
                  reimbursements={k: float(v or 0) for k, v in (d.get("reimbursements") or {}).items()},
                  pf_applicable=d.get("pf_applicable", True), pf_on_full_basic=d.get("pf_on_full_basic", False),
                  vpf_percent=d.get("vpf_percent") or 12, nps_percent=d.get("nps_percent") or 0,
                  nps_amount=d.get("nps_amount"))


def _clean(field: str, value):
    """Validate and normalise one field value (ValueError with a readable message when wrong)."""
    if field in TEXT:
        v = str(value).strip() if value not in (None, "") else None
        if v and field in ("pan", "ifsc", "cadre", "grade"):
            v = v.upper().replace(" ", "")
        if v and field == "bank_account":
            v = re.sub(r"\s", "", v)
        if field == "name" and not v:
            raise ValueError("Name is required")
        if v and field == "email" and not _EMAIL.match(v):
            raise ValueError(f"Not a valid email address: {v}")
        if v and field == "pan" and not _PAN.match(v):
            raise ValueError(f"PAN must look like ABCDE1234F: {v}")
        if v and field == "ifsc" and not _IFSC.match(v):
            raise ValueError(f"IFSC must look like ABCD0123456: {v}")
        return v
    if field in MONEY + PERCENT:
        v = float(value or 0)
        if v < 0:
            raise ValueError(f"{field} cannot be negative")
        return v
    if field in OPTIONAL_MONEY or field == "variable_percent":
        if value in (None, ""):
            return None
        v = float(value)
        if v < 0:
            raise ValueError(f"{field} cannot be negative")
        return v
    if field in FLAGS:
        return value if isinstance(value, bool) else str(value).strip().lower() in ("yes", "y", "true", "1")
    if field in DATES:
        if value in (None, ""):
            return None
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        return date.fromisoformat(str(value)[:10])
    if field == "reimbursements":
        if not isinstance(value, dict):
            raise ValueError("reimbursements must be an object")
        bad = set(value) - set(REIMBURSEMENT_KEYS)
        if bad:
            raise ValueError("Unknown reimbursement: " + ", ".join(sorted(bad)))
        return json.dumps({k: float(value.get(k) or 0) for k in REIMBURSEMENT_KEYS})
    raise ValueError(f"Unknown field {field}")


def _comparable(e: PayrollEmployee, field: str):
    v = getattr(e, field)
    if field in MONEY + PERCENT + OPTIONAL_MONEY + ("variable_percent",):
        return _f(v)
    return v


def apply_changes(session: Session, code: str, values: dict, actor: str, source: str) -> tuple[PayrollEmployee, dict]:
    """Create or update one salary-master row; returns (row, {field: [old, new]}) and records the history."""
    code = code.strip().upper()
    if not re.match(r"^[A-Z0-9_-]{2,50}$", code):
        raise ValueError(f"Not a valid employee code: {code}")
    cleaned = {field: _clean(field, raw) for field, raw in values.items() if field in EDITABLE}   # all valid, or nothing
    e = session.get(PayrollEmployee, code)
    new = e is None
    if new:
        e = PayrollEmployee(code=code, name=str(cleaned.get("name") or code), reimbursements="{}", source=source)
        session.add(e)
    changes = {}
    for field, value in cleaned.items():
        old = None if new else _comparable(e, field)
        setattr(e, field, value)
        cmp_new = json.loads(value) if field == "reimbursements" else value
        cmp_old = json.loads(old) if (field == "reimbursements" and old) else old
        if new or cmp_old != cmp_new:
            if field in SENSITIVE:
                changes[field] = [mask(cmp_old), mask(cmp_new)]
            elif field in DATES:
                changes[field] = [cmp_old.isoformat() if cmp_old else None, cmp_new.isoformat() if cmp_new else None]
            else:
                changes[field] = [cmp_old, cmp_new]
    if changes:
        e.updated_by = actor
        e.source = source
        session.add(PayrollEmployeeChange(employee_code=code, action="NEW" if new else "UPDATED",
                                          changes=json.dumps(changes, default=str), source=source, actor=actor))
    session.flush()
    return e, changes


def import_salary_sheet(session: Session, content: bytes, password: str | None, policy: PayrollPolicy, actor: str,
                        deactivate_missing: bool = False) -> dict:
    sheet = read_salary_sheet(content, password)
    added = updated = unchanged = 0
    seen = set()
    for row in sheet.rows:
        fields = master_fields(row.master, policy)
        fields["reimbursements"] = fields["reimbursements"]
        fields["is_active"] = True
        if not fields.get("name"):
            fields["name"] = row.code
        existed = session.get(PayrollEmployee, row.code) is not None
        _, changes = apply_changes(session, row.code, {k: v for k, v in fields.items() if k != "code"}, actor, "SHEET")
        seen.add(row.code)
        if not existed:
            added += 1
        elif changes:
            updated += 1
        else:
            unchanged += 1
    deactivated = 0
    if deactivate_missing:
        for e in session.scalars(select(PayrollEmployee).where(PayrollEmployee.is_active.is_(True))):
            if e.code not in seen:
                apply_changes(session, e.code, {"is_active": False}, actor, "SHEET")
                deactivated += 1
    return {"sheet": sheet.sheet, "title": sheet.title, "month_hint": sheet.month_hint, "rows": len(sheet.rows),
            "added": added, "updated": updated, "unchanged": unchanged, "deactivated": deactivated,
            "warnings": sheet.warnings, "month_inputs": {r.code: r.month for r in sheet.rows}}


DETAIL_COLUMNS = (("code", "Employee Code"), ("name", "Employee Name"), ("email", "Email"), ("gender", "Gender"),
                  ("date_of_joining", "Date of Joining"), ("date_of_leaving", "Date of Leaving"),
                  ("bank_name", "Bank Name"), ("bank_account", "Bank Account Number"), ("ifsc", "IFSC"), ("pan", "PAN"),
                  ("uan", "UAN"), ("pf_number", "EPF Account No"), ("esi_number", "ESI No"),
                  ("monthly_tds", "Monthly TDS"))


def details_template(session: Session) -> bytes:
    """Excel with one row per salary-master employee and the details columns (filled where known)."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Employee details"
    ws.append([label for _, label in DETAIL_COLUMNS])
    for e in session.scalars(select(PayrollEmployee).order_by(PayrollEmployee.code)):
        d = to_dict(e, reveal=True)
        append_safe(ws, [d.get(k) for k, _ in DETAIL_COLUMNS])
    for col, width in zip("ABCDEFGHIJKLMN", (14, 28, 32, 10, 14, 14, 18, 22, 14, 12, 16, 18, 14, 12)):
        ws.column_dimensions[col].width = width
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def import_details(session: Session, content: bytes, password: str | None, actor: str) -> dict:
    wb = open_workbook(content, password)
    ws = wb.worksheets[0]
    by_label = {re.sub(r"[^a-z0-9]+", " ", label.lower()).strip(): key for key, label in DETAIL_COLUMNS}
    by_label.update({"emp code": "code", "code": "code", "bank account": "bank_account", "account number": "bank_account",
                     "epf no": "pf_number", "pf no": "pf_number", "esic no": "esi_number", "tds": "monthly_tds"})
    header = [re.sub(r"[^a-z0-9]+", " ", str(c.value or "").lower()).strip() for c in ws[1]]
    cols = {i: by_label[h] for i, h in enumerate(header) if h in by_label}
    if "code" not in cols.values():
        raise SheetError("The first row must have an 'Employee Code' column.")
    updated, unknown, errors = 0, [], []
    for r, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        values = {cols[i]: v for i, v in enumerate(row) if i in cols}
        code = str(values.pop("code") or "").strip().upper()
        if not code:
            continue
        if session.get(PayrollEmployee, code) is None:
            unknown.append(code)
            continue
        values.pop("name", None)
        values = {k: v for k, v in values.items() if v not in (None, "")}
        try:
            _, changes = apply_changes(session, code, values, actor, "DETAILS")
        except ValueError as exc:
            errors.append(f"Row {r} ({code}): {exc}")
            continue
        updated += 1 if changes else 0
    return {"updated": updated, "not_in_salary_master": unknown, "errors": errors}
