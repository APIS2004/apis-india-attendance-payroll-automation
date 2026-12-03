"""Module 4 payroll end to end through the API: salary sheet import (password protected), employee details, a monthly
run with LOP from attendance, checks, maker-checker approval, lock, export, and sharing payslips with employees.
Synthetic employees and figures only."""

from __future__ import annotations

import email
import email.policy
import io
import json
from datetime import date

from msoffcrypto.format.ooxml import OOXMLFile
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from pypdf import PdfReader
from sqlalchemy import select

from api.main import CSRF_HEADER, create_app
from database.connection import session_scope
from database.models.audit import UserActivityLog
from database.models.daily import DayUpload, EmployeeDay
from database.models.payroll import PayrollRun
from tests.conftest import TEST_PASSWORD

H = {CSRF_HEADER: "1"}
SHEET_PASSWORD = "Sheet-Pass-1"
MONTH = "2026-10"

HEADERS = ["Sr. no.", "Employee Code", "Employee Name", "Department ", "Designation", "Category", "Cadre", "Grade", "ESIC",
           "Mediclaim Opt Out", "VPF", "VPF %", "Date of Joining", "Work Location ", "Min Wages", "NEW CTC", "Variable Salary",
           "Employer NPS", "Employer PF", "Employer ESIC", "Mediclaim", "Gift Reimbursement ", "Gross Salary",
           "Basic Salary (Inclusive of DA/VDA)", "House Rent Allowance (HRA)", "Child Education Allowance (CEA) @",
           "Leave Travel Allowance (LTA)", "Special Allowance (Flexi Pay)", "GROSS EARNINGS", "Meal Vocher Reimbursement ",
           "Telephone-Handset / Accessories & Internet Reimbursement", "Health & Wellness Reimbursement",
           "Fuel & Vehicle Maintenance Reimbursement", "Gross Reimburesement Salary", "TOTAL Days", "Paid Days", "LOP Days",
           "Basic Salary (Inclusive of DA/VDA)", "Varibale", "Arrear/ Extra", "Total Gross Earned", "TDS", "PF EMPLOYEE",
           "ESIC EMPLOYEE", "Loan Amount", "Sal Advance", "Other Deductions", "NPS"]
# code, name, cadre, grade, vpf, min wage, ctc, employer pf, mediclaim, gift, basic, cea, meal, tel, health, fuel, tds, nps
PEOPLE = [
    ("TS0001", "Asha Synth", "C", "C1", "Yes", 24500, 300000, 1800, 900, 1250, 150000, 6000, 9600, 5000, 3000, 5000, 35000,
     "=ROUND(AL4*10%,0)"),
    ("TS0002", "Ravi Synth", "O", "O5", None, 24500, 40000, 1800, 700, 0, 24500, 0, 0, 0, 0, 0, 0, 0),
    ("TS0003", "Kiran Synth", "W", "W3", None, 18600, 21000, 1800, 0, 0, 18600, 0, 0, 0, 0, 0, 0, 0),
]


def salary_sheet(password: str | None = SHEET_PASSWORD) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Oct'26"
    ws["A1"] = "Salary Sheet- October, 2026"
    for i, h in enumerate(HEADERS, start=1):
        ws.cell(3, i, h)
    for n, (code, name, cadre, grade, vpf, mw, ctc, epf, med, gift, basic, cea, meal, tel, health, fuel, tds, nps) in \
            enumerate(PEOPLE, start=1):
        variable = round(ctc * 0.08) if grade == "C1" else 0
        row = [n, code, name, "Finance", "Manager", "HO", cadre, grade, "NO", None, vpf, 12 if vpf else None,
               date(2020, 1, 1), "Delhi", mw, ctc, variable, 0, epf, 0, med, gift, None, basic, None, cea, 0, None, None,
               meal, tel, health, fuel, None, 31, 31, 0, None, 0, 0, None, tds, None, None, 0, 0, 0, nps]
        for i, v in enumerate(row, start=1):
            ws.cell(3 + n, i, v)
    buf = io.BytesIO()
    wb.save(buf)
    if not password:
        return buf.getvalue()
    out = io.BytesIO()
    buf.seek(0)
    OOXMLFile(buf).encrypt(password, out)
    return out.getvalue()


def details_book() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(["Employee Code", "Email", "Gender", "Bank Name", "Bank Account Number", "IFSC", "PAN", "UAN"])
    ws.append(["TS0001", "asha@example.com", "Female", "Test Bank", "000111222333", "TEST0000001", "ABCDE1234F", "100000000001"])
    ws.append(["TS0002", "ravi@example.com", "Male", "Test Bank", "000111222444", "TEST0000001", "ABCDE1234G", None])
    ws.append(["NOPE01", "x@example.com"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture
def app(settings, engine, make_user):
    make_user("payroll1", ["PAYROLL"])
    make_user("admin1", ["ADMIN"])
    make_user("admin2", ["ADMIN"])
    make_user("hr1", ["HR"])
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "local"})})
    return create_app(local, engine)


def login(c: TestClient, user: str) -> None:
    c.post("/api/v1/auth/logout", headers=H)
    r = c.post("/api/v1/auth/login", json={"username": user, "password": TEST_PASSWORD}, headers=H)
    assert r.status_code == 200, r.text


def _absent(engine, code: str, day: date, status: str = "ABSENT") -> None:
    with session_scope(engine) as s:
        up = DayUpload(report_date=day, is_current=True, employees=1, insights="{}", rules="{}", uploaded_by="t")
        s.add(up)
        s.flush()
        s.add(EmployeeDay(upload_id=up.upload_id, employee_code=code, employee_name=code, category="HO", status=status))


def _setup_master(c: TestClient) -> dict:
    login(c, "payroll1")
    r = c.post("/api/v1/payroll/employees/import-sheet", headers=H,
               files={"file": ("salary.xlsx", salary_sheet(password=None), XLSX)})
    assert r.status_code == 200, r.text
    r = c.post("/api/v1/payroll/employees-details/import", headers=H, files={"file": ("details.xlsx", details_book(), XLSX)})
    assert r.status_code == 200 and r.json()["updated"] == 2 and r.json()["not_in_salary_master"] == ["NOPE01"]
    return r.json()


def test_permissions(app):
    with TestClient(app, base_url="http://localhost") as c:
        login(c, "hr1")
        assert c.get("/api/v1/payroll/overview").status_code == 403
        slugs = {p["slug"] for p in c.get("/api/v1/auth/me").json()["navigation"]}
        assert not slugs & {"payroll", "payroll-run", "payroll-master", "payroll-payslips", "payroll-policy"}
        login(c, "payroll1")
        assert c.get("/api/v1/payroll/overview").status_code == 200
        assert c.put("/api/v1/payroll/policy", json={"policy": {"cutoff_day": 25}}, headers=H).status_code == 403
        assert c.post("/api/v1/payroll/policy/approve", json={}, headers=H).status_code == 403


def test_password_protected_sheet_import(app):
    with TestClient(app, base_url="http://localhost") as c:
        login(c, "payroll1")
        files = {"file": ("salary.xlsx", salary_sheet(), XLSX)}
        r = c.post("/api/v1/payroll/employees/import-sheet", headers=H, files=files)
        assert r.status_code == 422 and "password" in r.json()["detail"]
        r = c.post("/api/v1/payroll/employees/import-sheet", headers=H, files=files, data={"password": "wrong"})
        assert r.status_code == 422 and "not right" in r.json()["detail"]
        r = c.post("/api/v1/payroll/employees/import-sheet", headers=H, files=files, data={"password": SHEET_PASSWORD})
        assert r.status_code == 200 and r.json()["added"] == 3 and r.json()["month_hint"] == "2026-10"
        e = c.get("/api/v1/payroll/employees/TS0001").json()
        assert e["employee"]["nps_percent"] == 10 and e["employee"]["pf_on_full_basic"] is True
        assert e["employee"]["basic"] is None and e["employee"]["cea"] is None          # follow the rules, no overrides
        assert e["structure"]["basic"] == 150000 and e["structure"]["hra"] == 75000 and e["structure"]["cea"] == 6000
        again = c.post("/api/v1/payroll/employees/import-sheet", headers=H, files=files, data={"password": SHEET_PASSWORD})
        assert again.json()["unchanged"] == 3


def test_month_run_approval_and_payslips(app, engine, settings):
    _absent(engine, "TS0002", date(2026, 10, 6))
    _absent(engine, "TS0002", date(2026, 10, 7), "HALF_DAY")
    with TestClient(app, base_url="http://localhost") as c:
        _setup_master(c)
        login(c, "admin1")
        r = c.post("/api/v1/payroll/policy/approve", json={"reference": "Test approval"}, headers=H)
        assert r.status_code == 200 and r.json()["policy"]["approved"] is True

        login(c, "payroll1")
        run = c.post("/api/v1/payroll/runs", json={"month": MONTH}, headers=H).json()
        assert run["status"] == "DRAFT" and run["policy_approved"] is True
        assert c.post("/api/v1/payroll/runs", json={"month": MONTH}, headers=H).status_code == 409
        rid = run["id"]
        body = c.get(f"/api/v1/payroll/runs/{rid}").json()
        lines = {ln["code"]: ln for ln in body["lines"]}
        assert set(lines) == {"TS0001", "TS0002", "TS0003"}
        assert lines["TS0002"]["paid_days"] == 29.5 and lines["TS0002"]["lop_days"] == 1.5     # absent + half day
        assert {c_["code"] for c_ in lines["TS0003"]["checks"]} >= {"NO_EMAIL", "NO_BANK", "NO_PAN"}
        assert lines["TS0001"]["inputs"]["tds"] == 0
        # month inputs: TDS typed in
        r = c.put(f"/api/v1/payroll/runs/{rid}/lines/TS0001/inputs", json={"tds": 35000}, headers=H)
        assert r.status_code == 200 and r.json()["net_pay"] == 194450
        assert r.json()["master"]["bank_account"].endswith("2333") and "*" in r.json()["master"]["bank_account"]

        assert c.post(f"/api/v1/payroll/runs/{rid}/submit", json={}, headers=H).status_code == 200
        assert c.put(f"/api/v1/payroll/runs/{rid}/lines/TS0001/inputs", json={"tds": 1}, headers=H).status_code == 409
        assert c.post(f"/api/v1/payroll/runs/{rid}/approve", json={}, headers=H).status_code == 403   # no approve right

        login(c, "admin1")
        r = c.post(f"/api/v1/payroll/runs/{rid}/reject", json={"comment": ""}, headers=H)
        assert r.status_code == 409                                       # a reason is required
        assert c.post(f"/api/v1/payroll/runs/{rid}/reject", json={"comment": "check TDS"}, headers=H).json()["status"] == "DRAFT"
        # maker-checker: admin1 submits, so admin1 cannot approve
        assert c.post(f"/api/v1/payroll/runs/{rid}/submit", json={}, headers=H).status_code == 200
        r = c.post(f"/api/v1/payroll/runs/{rid}/approve", json={}, headers=H)
        assert r.status_code == 403 and "someone other" in r.json()["detail"]
        with session_scope(engine) as s:                                  # the refusal is in the audit log
            assert s.scalar(select(UserActivityLog).where(UserActivityLog.action == "PAYROLL_APPROVE",
                                                          UserActivityLog.outcome == "DENIED")) is not None
            assert s.get(PayrollRun, rid).status == "SUBMITTED"
        assert c.post(f"/api/v1/payroll/runs/{rid}/payslips/send", json={}, headers=H).status_code == 409   # not locked

        login(c, "admin2")
        assert c.post(f"/api/v1/payroll/runs/{rid}/approve", json={"comment": "ok"}, headers=H).json()["status"] == "APPROVED"
        locked = c.post(f"/api/v1/payroll/runs/{rid}/lock", headers=H).json()
        assert locked["status"] == "LOCKED" and locked["payslips"] == {"PENDING": 2, "SKIPPED": 1}

        pdf = c.get(f"/api/v1/payroll/runs/{rid}/payslips/TS0001.pdf")
        assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
        assert "DRAFT" not in PdfReader(io.BytesIO(pdf.content)).pages[0].extract_text()

        sent = c.post(f"/api/v1/payroll/runs/{rid}/payslips/send", json={}, headers=H).json()
        assert sent["sent"] == {"SAVED": 2} and sent["mode"] == "test"
        assert c.post(f"/api/v1/payroll/runs/{rid}/payslips/send", json={}, headers=H).json()["sent"] == {}   # never twice
        assert c.post(f"/api/v1/payroll/runs/{rid}/payslips/send", json={"resend": True}, headers=H).status_code == 422
        again = c.post(f"/api/v1/payroll/runs/{rid}/payslips/send", json={"codes": ["TS0002"], "resend": True}, headers=H)
        assert again.json()["sent"] == {"SAVED": 1}

        rows = {r_["code"]: r_ for r_ in c.get(f"/api/v1/payroll/runs/{rid}/payslips").json()["rows"]}
        assert rows["TS0003"]["status"] == "SKIPPED" and rows["TS0001"]["status"] == "SAVED"

        xl = load_workbook(io.BytesIO(c.get(f"/api/v1/payroll/runs/{rid}/export").content))
        assert xl.sheetnames == ["Salary register", "Bank advice", "PF", "ESIC", "TDS", "Summary"]
        bank = {r_[0]: r_ for r_ in xl["Bank advice"].iter_rows(min_row=2, values_only=True)}
        assert bank["TS0001"][3] == "000111222333" and bank["TS0001"][5] == 194450

        events = [e["action"] for e in c.get(f"/api/v1/payroll/runs/{rid}").json()["events"]]
        assert events[:3] == ["CREATED", "CALCULATED", "INPUTS_CHANGED"] and "PAYSLIPS_SENT" in events

    outbox = settings.storage.area("outbox") / f"payslips-{MONTH}"
    emls = sorted(outbox.glob("*.eml"))
    assert len(emls) == 3
    msg = email.message_from_bytes(emls[0].read_bytes(), policy=email.policy.default)
    assert msg["To"] in ("asha@example.com", "ravi@example.com")
    attachment = next(p for p in msg.walk() if p.get_content_type() == "application/pdf")
    reader = PdfReader(io.BytesIO(attachment.get_payload(decode=True)))
    assert reader.is_encrypted                                            # password: the PAN
    pan = "ABCDE1234F" if msg["To"] == "asha@example.com" else "ABCDE1234G"
    assert reader.decrypt(pan)
    assert pan not in msg.get_body(("plain",)).get_content()             # the email never states the password


def test_draft_policy_keeps_payslips_from_employees(app):
    with TestClient(app, base_url="http://localhost") as c:
        _setup_master(c)
        run = c.post("/api/v1/payroll/runs", json={"month": MONTH}, headers=H).json()
        assert run["policy_approved"] is False
        rid = run["id"]
        c.post(f"/api/v1/payroll/runs/{rid}/submit", json={}, headers=H)
        login(c, "admin1")
        c.post(f"/api/v1/payroll/runs/{rid}/approve", json={}, headers=H)
        c.post(f"/api/v1/payroll/runs/{rid}/lock", headers=H)
        r = c.post(f"/api/v1/payroll/runs/{rid}/payslips/send", json={}, headers=H)
        assert r.status_code == 409 and "not approved" in r.json()["detail"]
        pdf = c.get(f"/api/v1/payroll/runs/{rid}/payslips/TS0001.pdf").content
        assert "DRAFT" in PdfReader(io.BytesIO(pdf)).pages[0].extract_text()


def test_policy_change_needs_new_approval_and_inputs_workbook(app):
    with TestClient(app, base_url="http://localhost") as c:
        _setup_master(c)
        login(c, "admin1")
        c.post("/api/v1/payroll/policy/approve", json={}, headers=H)
        p = c.put("/api/v1/payroll/policy", json={"policy": {**c.get("/api/v1/payroll/policy").json()["policy"]["policy"],
                                                            "cutoff_day": 25}}, headers=H).json()["policy"]
        assert p["approved"] is False and p["version"] == 2 and p["policy"]["cutoff_day"] == 25
        bad = c.put("/api/v1/payroll/policy", json={"policy": {"cutoff_day": 40}}, headers=H)
        assert bad.status_code == 422

        rid = c.post("/api/v1/payroll/runs", json={"month": MONTH}, headers=H).json()["id"]
        wb = Workbook()
        wb.active.append(["Employee Code", "TDS", "Arrear", "Paid Days", "Remarks"])
        wb.active.append(["TS0002", 1500, 2000, 30, "=cmd()"])
        buf = io.BytesIO()
        wb.save(buf)
        r = c.post(f"/api/v1/payroll/runs/{rid}/inputs/import", headers=H,
                   files={"file": ("inputs.xlsx", buf.getvalue(), XLSX)})
        assert r.status_code == 200 and r.json()["applied"] == 1
        ln = c.get(f"/api/v1/payroll/runs/{rid}/lines/TS0002").json()
        assert ln["paid_days"] == 30 and ln["result"]["deductions"]["tds"] == 1500
        assert any(ch["code"] == "PAID_DAYS_OVERRIDDEN" for ch in ln["checks"])
        assert ln["attendance"]["attendance_to"] == "2026-10-25"
        assert c.delete(f"/api/v1/payroll/runs/{rid}", headers=H).json() == {"deleted": MONTH}


def test_salary_master_edit_and_history(app):
    with TestClient(app, base_url="http://localhost") as c:
        _setup_master(c)
        r = c.put("/api/v1/payroll/employees/TS0002", json={"ctc": 42000, "pan": "bad", "email": "r@example.com"}, headers=H)
        assert r.status_code == 422                                          # nothing saved when one value is wrong
        assert c.get("/api/v1/payroll/employees/TS0002").json()["employee"]["ctc"] == 40000
        r = c.put("/api/v1/payroll/employees/TS0002", json={"ctc": 42000, "bank_account": "********2444"}, headers=H)
        assert r.status_code == 200 and r.json()["changed"] == ["ctc"]      # a masked value is never written back
        hist = c.get("/api/v1/payroll/employees/TS0002").json()["history"]
        assert hist[0]["changes"] == {"ctc": [40000.0, 42000.0]}
        full = c.get("/api/v1/payroll/employees/TS0002", params={"reveal": True}).json()["employee"]
        assert full["bank_account"] == "000111222444"
        details = load_workbook(io.BytesIO(c.get("/api/v1/payroll/employees-details/template").content)).active
        assert [c_.value for c_ in details[1]][:3] == ["Employee Code", "Employee Name", "Email"]
        assert json.dumps(c.get("/api/v1/payroll/employees").json()).count("000111222444") == 0
