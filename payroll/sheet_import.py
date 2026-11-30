"""Read APIS's "HO Employee's Salary Sheet" workbook (the monthly salary sheet HR keeps in Excel).

Columns are found by their header text in the header row (the row with "Employee Code"), never by position, because the
layout changes between months (August has 87 columns, October 72). A header that appears twice (e.g. "Basic Salary" in the
fixed and the earned block) is taken from its FIRST block for the salary master and from the earned block for checks.

Two things come out:
  * the salary master per employee (CTC, cadre, grade, minimum wage, reimbursements, VPF, NPS %, ...)
  * that month's inputs (paid days, variable paid, arrears, TDS, loan, advance, other deductions)

Password-protected workbooks (Excel "Encrypt with password") are opened with the password given at upload; the
password is used once in memory and never stored or logged.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime

import openpyxl

from payroll.policy import REIMBURSEMENT_KEYS


class SheetError(ValueError):
    pass


def open_workbook(content: bytes, password: str | None = None, data_only: bool = True):
    """Open an .xlsx, decrypting it first when it is password protected."""
    stream = io.BytesIO(content)
    if content[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":          # OLE container = encrypted Office file
        try:
            import msoffcrypto
        except ImportError:                                           # pragma: no cover - listed in requirements.txt
            raise SheetError("This workbook is password protected and the decryption library is not installed.") from None
        if not password:
            raise SheetError("This workbook is password protected: enter its password.")
        out = io.BytesIO()
        try:
            office = msoffcrypto.OfficeFile(stream)
            office.load_key(password=password)
            office.decrypt(out)
        except Exception:
            raise SheetError("The password is not right for this workbook.") from None
        stream = io.BytesIO(out.getvalue())
    try:
        return openpyxl.load_workbook(stream, data_only=data_only)
    except Exception:
        raise SheetError("This file is not an Excel workbook (.xlsx).") from None


def _norm(text) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


# field -> header texts (normalised) that may hold it
MASTER_HEADERS = {
    "code": ["employee code", "emp code", "code"],
    "name": ["employee name", "name"],
    "department": ["department"],
    "designation": ["designation"],
    "category": ["category"],
    "cadre": ["cadre"],
    "grade": ["grade"],
    "esic_flag": ["esic"],
    "mediclaim_opt_out": ["mediclaim opt out"],
    "vpf": ["vpf"],
    "vpf_percent": ["vpf"],
    "date_of_joining": ["date of joining", "doj"],
    "location": ["work location", "location"],
    "min_wages": ["min wages", "minimum wages"],
    "ctc": ["new ctc", "ctc"],
    "variable": ["variable salary"],
    "employer_nps": ["employer nps"],
    "employer_pf_ctc": ["employer pf"],
    "employer_esic_ctc": ["employer esic"],
    "mediclaim": ["mediclaim"],
    "gift": ["gift reimbursement"],
    "basic": ["basic salary inclusive of da vda", "basic salary"],
    "cea": ["child education allowance cea", "child education allowance"],
    "lta": ["leave travel allowance lta", "leave travel allowance"],
    "meal_voucher": ["meal vocher reimbursement", "meal voucher reimbursement"],
    "telephone": ["telephone handset accessories internet reimbursement"],
    "health": ["health wellness reimbursement"],
    "books": ["books periodicals professional development reimbursement"],
    "uniform": ["uniform attire reimbursement"],
    "fuel": ["fuel vehicle maintenance reimbursement"],
    "driver": ["driver chauffer salary", "driver chauffeur salary"],
    "car_lease": ["car lease company car benefit"],
    # month inputs / results
    "total_days": ["total days"],
    "paid_days": ["paid days"],
    "variable_pay": ["varibale", "variable"],
    "arrear": ["arrear extra", "arrear"],
    "tds": ["tds"],
    "pf_employee": ["pf employee"],
    "esic_employee": ["esic employee"],
    "loan": ["loan amount", "loan"],
    "advance": ["sal advance", "salary advance"],
    "other_deductions": ["other deductions"],
    "nps": ["nps"],
    "net_salary": ["salary net pay"],
}
# "VPF %" normalises to "vpf" too: the first "vpf" header is the Yes/No flag, the second the percent.
SECOND_OCCURRENCE = {"vpf_percent"}
EARNED_BLOCK = {"basic_earned": "basic", "total_gross_earned": None}


@dataclass
class SheetRow:
    code: str
    master: dict
    month: dict
    expected: dict                      # the sheet's own results, for the reconciliation check
    row: int


@dataclass
class SheetResult:
    sheet: str
    title: str | None
    month_hint: str | None
    rows: list[SheetRow] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _num(v) -> float:
    if v is None or v == "":
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        return 0.0


def _yes(v) -> bool:
    return str(v or "").strip().lower() in ("yes", "y", "true", "1")


def _month_hint(title: str | None, sheet: str) -> str | None:
    months = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
    for text in (sheet, title or ""):
        m = re.search(r"([A-Za-z]{3})[a-z]*\W*'?\s*(\d{2,4})", text)
        if m and m.group(1).lower() in months:
            y = int(m.group(2))
            y = y + 2000 if y < 100 else y
            return f"{y:04d}-{months[m.group(1).lower()]:02d}"
    return None


def read_salary_sheet(content: bytes, password: str | None = None) -> SheetResult:
    wb = open_workbook(content, password, data_only=True)
    try:
        wf = open_workbook(content, password, data_only=False)       # formulas: NPS % and VPF are read from them
    except SheetError:
        wf = None
    ws = wb.worksheets[0]
    fs = wf.worksheets[0] if wf else None
    header_row = None
    for r in range(1, min(ws.max_row, 15) + 1):
        if any(_norm(ws.cell(r, c).value) == "employee code" for c in range(1, min(ws.max_column, 200) + 1)):
            header_row = r
            break
    if header_row is None:
        raise SheetError("No 'Employee Code' header found in the first 15 rows of the first sheet.")
    max_col = max((c for c in range(1, min(ws.max_column, 400) + 1) if ws.cell(header_row, c).value not in (None, "")),
                  default=0)
    headers = [(c, _norm(ws.cell(header_row, c).value)) for c in range(1, max_col + 1)]
    occurrences: dict[str, list[int]] = {}
    for c, h in headers:
        occurrences.setdefault(h, []).append(c)

    def col(fieldname: str, occurrence: int = 0) -> int | None:
        for h in MASTER_HEADERS[fieldname]:
            cols = occurrences.get(h)
            if cols and len(cols) > occurrence:
                return cols[occurrence]
        return None

    cols = {f: col(f, 1 if f in SECOND_OCCURRENCE else 0) for f in MASTER_HEADERS}
    cols["basic_earned"] = col("basic", 1)
    total_gross_earned = occurrences.get("total gross earned", [None])[0]
    if cols["code"] is None or cols["ctc"] is None:
        raise SheetError("The sheet needs at least 'Employee Code' and 'NEW CTC' columns.")
    title = ws.cell(1, 1).value if isinstance(ws.cell(1, 1).value, str) else None
    result = SheetResult(sheet=ws.title, title=title, month_hint=_month_hint(title, ws.title))
    missing = [f for f in ("cadre", "grade", "min_wages", "paid_days", "total_days") if cols[f] is None]
    if missing:
        result.warnings.append("Columns not found (left empty): " + ", ".join(missing))

    seen: set[str] = set()
    for r in range(header_row + 1, ws.max_row + 1):
        code = ws.cell(r, cols["code"]).value
        if not isinstance(code, str) or not re.match(r"^[A-Za-z]{1,6}\d+", code.strip()):
            continue
        code = code.strip().upper()
        if code in seen:
            result.warnings.append(f"Row {r}: {code} appears twice; the first row is used")
            continue
        seen.add(code)

        def v(f: str):
            c = cols.get(f)
            return ws.cell(r, c).value if c else None

        def formula(f: str) -> str:
            c = cols.get(f)
            val = fs.cell(r, c).value if (fs is not None and c) else None
            return val if isinstance(val, str) else ""

        ctc = _num(v("ctc"))
        basic_e = _num(ws.cell(r, cols["basic_earned"]).value) if cols["basic_earned"] else 0.0
        nps_pct = 0.0
        m = re.search(r"\*\s*(\d+(?:\.\d+)?)%", formula("nps"))
        if m:
            nps_pct = float(m.group(1))
        elif _num(v("nps")) and basic_e:
            nps_pct = round(_num(v("nps")) / basic_e * 100, 2)
        nps_raw = fs.cell(r, cols["nps"]).value if (fs is not None and cols["nps"]) else None
        nps_amount = float(nps_raw) if isinstance(nps_raw, (int, float)) and nps_raw else None
        pf_f = formula("pf_employee")
        pf_raw = fs.cell(r, cols["pf_employee"]).value if (fs is not None and cols["pf_employee"]) else None
        pf_applicable = not (isinstance(pf_raw, (int, float)) and pf_raw == 0 and basic_e > 0)
        vpf = _yes(v("vpf")) or (bool(pf_f) and "IF(" not in pf_f.upper() and "MIN(" not in pf_f.upper())
        basic_raw = fs.cell(r, cols["basic"]).value if (fs is not None and cols["basic"]) else None
        basic_fixed = float(basic_raw) if isinstance(basic_raw, (int, float)) else None
        doj = v("date_of_joining")
        master = {
            "code": code, "name": str(v("name") or "").strip(), "department": str(v("department") or "").strip() or None,
            "designation": str(v("designation") or "").strip() or None, "category": str(v("category") or "").strip() or None,
            "cadre": str(v("cadre") or "").strip().upper() or None, "grade": str(v("grade") or "").strip().upper() or None,
            "esic_flag": _yes(v("esic_flag")), "mediclaim_opt_out": _yes(v("mediclaim_opt_out")),
            "pf_applicable": pf_applicable, "pf_on_full_basic": vpf, "vpf_percent": _num(v("vpf_percent")) or 12.0,
            "nps_percent": 0.0 if nps_amount is not None else nps_pct, "nps_amount": nps_amount, "basic_sheet": basic_fixed,
            "date_of_joining": (doj.date() if isinstance(doj, datetime) else doj if isinstance(doj, date) else None),
            "location": str(v("location") or "").strip() or None, "min_wages": _num(v("min_wages")), "ctc": ctc,
            "employer_nps": _num(v("employer_nps")), "employer_pf_ctc": _num(v("employer_pf_ctc")),
            "employer_esic_ctc": _num(v("employer_esic_ctc")), "mediclaim": _num(v("mediclaim")), "gift": _num(v("gift")),
            "lta": _num(v("lta")), "cea_sheet": _num(v("cea")),
            "variable_percent_sheet": round(_num(v("variable")) / ctc * 100, 4) if ctc else 0.0,
            "reimbursements": {k: _num(v(k)) for k in REIMBURSEMENT_KEYS},
        }
        month = {"total_days": _num(v("total_days")) or None, "paid_days": _num(v("paid_days")) if cols["paid_days"] else None,
                 "variable_pay": _num(v("variable_pay")), "arrear": _num(v("arrear")), "tds": _num(v("tds")),
                 "loan": _num(v("loan")), "advance": _num(v("advance")), "other_deductions": _num(v("other_deductions"))}
        expected = {"basic_earned": basic_e,
                    "gross_earned": _num(ws.cell(r, total_gross_earned).value) if total_gross_earned else None,
                    "pf_employee": _num(v("pf_employee")), "esic_employee": _num(v("esic_employee")), "nps": _num(v("nps")),
                    "net_salary": _num(v("net_salary")) if cols["net_salary"] else None}
        result.rows.append(SheetRow(code=code, master=master, month=month, expected=expected, row=r))
    if not result.rows:
        raise SheetError("No employee rows found under the header row.")
    return result


def master_fields(md: dict, policy) -> dict:
    """The salary-master values to store for one sheet row: rule-driven components are kept as overrides ONLY where the
    sheet differs from the policy's rule (a fixed Basic, a CEA or variable % that is not the cadre / grade default)."""
    from payroll.engine import Master, cea_amount, variable_percent

    probe = Master(code=md["code"], category=md["category"] or "", cadre=md["cadre"] or "", grade=md["grade"] or "",
                   designation=md["designation"] or "", min_wages=md["min_wages"], ctc=md["ctc"])
    rule_basic = max(md["ctc"] * policy.structure.basic_percent_of_ctc / 100, md["min_wages"])
    out = {k: md[k] for k in ("code", "name", "department", "designation", "category", "cadre", "grade", "esic_flag",
                              "mediclaim_opt_out", "pf_applicable", "pf_on_full_basic", "vpf_percent", "nps_percent",
                              "nps_amount", "date_of_joining", "location", "min_wages", "ctc", "employer_nps",
                              "employer_pf_ctc", "employer_esic_ctc", "mediclaim", "gift", "lta", "reimbursements")}
    out["basic"] = md["basic_sheet"] if md.get("basic_sheet") is not None and abs(md["basic_sheet"] - rule_basic) > 0.5 else None
    out["cea"] = md["cea_sheet"] if md["cea_sheet"] != cea_amount(probe, policy) else None
    out["variable_percent"] = (md["variable_percent_sheet"]
                               if abs(md["variable_percent_sheet"] - variable_percent(probe, policy)) > 0.01 else None)
    return out
