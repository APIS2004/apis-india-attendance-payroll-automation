"""Phase P12: the vendor catalogue "Pocket HRMS API" v1.4 - staging switch, blocked endpoints, reporting lines from the
employee master, official lists, "changed since", latest salary (VIEW_PAYROLL), timesheets / projects / clients and the
expense report. Synthetic data shaped like the catalogue's samples."""

from __future__ import annotations

import io
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from api.main import create_app
from database.connection import session_scope
from database.models.staff import PocketLookup, PocketReportingLine, PocketSalary, PocketSyncRun
from integrations.pockethrms import client as client_mod
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.client import PocketHRMSClient, parse_table_response
from integrations.pockethrms.errors import PocketHRMSForbiddenError
from integrations.pockethrms.mastersync import lookup_gaps, refresh_salaries, sync_lookups, sync_reporting_lines
from integrations.pockethrms.sync import sync_employees
from security.permissions import Perm

EMPS = [{"Code": "HO0001", "FName": "Asha", "Department": "Finance", "Category": "Staff", "EmpStatus": "Live"},
        {"Code": "HO0002", "FName": "Ravi", "Department": "Finanse", "Category": "Staff", "EmpStatus": "Live"},
        {"Code": "HO0016", "FName": "Pradeep", "Department": "Finance", "Category": "Staff", "EmpStatus": "Live"}]


def _client(handler, **kw):
    return PocketHRMSClient(auth=AuthenticationManager(token="unit-test-token"), backoff_seconds=0.0,
                            transport=httpx.MockTransport(handler), **kw)


def _json(body):
    return _client(lambda r: httpx.Response(200, json=body))


def _synced(engine):
    with session_scope(engine) as s:
        sync_employees(s, "t", client=_json(EMPS))


# ------------------------------------------------------------------ client
def test_staging_switch_and_blocked_endpoints():
    seen = []
    c = _client(lambda r: (seen.append(str(r.url)), httpx.Response(200, json=[]))[1], environment="staging")
    c.attendance.fetch(date(2026, 11, 13), date(2026, 11, 13))
    assert seen[0].startswith("https://essapistaging.pockethrms.com/api/EmployeeMaster/GetAttendanceAPI")
    assert client_mod.pocket_environment({"POCKET_HRMS_ENVIRONMENT": "staging"}) == "staging"
    assert client_mod.pocket_environment({}) == "production"
    for name in ("GetESSPassword", "GetEmployeeLending", "SaveSeparation", "UpdateMultipleEmployeeFields"):
        with pytest.raises(PocketHRMSForbiddenError):
            c._get_json(client_mod.PRODUCTION_BASE + "api/EmployeeMaster/" + name, endpoint_name="x")
    assert len(seen) == 1                                               # nothing was sent for the blocked ones


def test_changed_since_header_and_sp_paging():
    headers = []

    def handler(r):
        headers.append(r.headers)
        if "GetEmployeeMasterSP" in r.url.path:
            off = int(r.headers["OffSet"])
            return httpx.Response(200, json=[{"CODE": f"E{off + i}"} for i in range(500 if off == 0 else 3)])
        return httpx.Response(200, json=[])
    c = _client(handler)
    assert c.employees.fetch_all(modified_since=date(2026, 7, 1)).records == []
    assert headers[0]["ModifiedDate"] == ">=01/07/2026"
    rows = c.employees.fetch_fields_sp(("CODE", "POCKETREPORTINGMANAGER"))
    assert len(rows) == 503 and headers[-1]["OffSet"] == "500" and headers[-1]["EmployeeFields"] == "CODE,POCKETREPORTINGMANAGER"


def test_expense_answer_as_json_or_excel():
    assert parse_table_response(b'[{"Claim":"C1","Amount":120}]', "application/json", endpoint_name="x") == [{"Claim": "C1", "Amount": 120}]
    wb = Workbook()
    ws = wb.active
    ws.append(["HR Expense Report"])
    ws.append(["Employee Code", "Claim Date", "Amount", "Status"])
    ws.append(["HO0001", "01/11/2026", 450, "Pending"])
    buf = io.BytesIO()
    wb.save(buf)
    rows = parse_table_response(buf.getvalue(), "application/vnd.ms-excel", endpoint_name="x")
    assert rows == [{"Employee Code": "HO0001", "Claim Date": "01/11/2026", "Amount": 450, "Status": "Pending"}]


# ------------------------------------------------------------------ syncs
def test_reporting_lines_from_the_master_take_priority_and_resolve_codes(settings, engine, monkeypatch):
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    _synced(engine)
    with session_scope(engine) as s:
        out = sync_reporting_lines(s, "t", client=_json([{"CODE": "HO0001", "POCKETREPORTINGMANAGERString": "ho0016"},
                                                         {"CODE": "HO0002", "POCKETREPORTINGMANAGER": "Outside Person"},
                                                         {"CODE": "HO0002"}]))
        assert out.status == "SUCCESS" and out.records_inserted == 2
        a = s.get(PocketReportingLine, "HO0001")
        assert (a.manager_code, a.manager_name) == ("HO0016", "Pradeep")
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "none"})})
    with TestClient(create_app(local, engine), base_url="http://localhost") as c:
        row = next(e for e in c.get("/api/v1/staff/dashboard", params={"status": "ALL"}).json()["employees"] if e["code"] == "HO0001")
    assert row["reporting_manager"] == "Pradeep (HO0016)" and row["reporting_manager_source"] == "pocket_hrms_master"


def test_unknown_manager_field_is_a_failed_run_and_nothing_changes(engine):
    with session_scope(engine) as s:
        out = sync_reporting_lines(s, "t", client=_client(lambda r: httpx.Response(400, json={"message": "Invalid field"})))
        assert out.status == "FAILED" and s.query(PocketReportingLine).count() == 0


def test_lookups_sync_and_local_values_not_on_the_lists(settings, engine):
    from daily import employees as emp
    from demo.synthetic import build_master_xlsx

    def handler(r):
        if "GetCategories" in r.url.path:
            return httpx.Response(200, json={"1": "Staff", "2": "Worker"})
        return httpx.Response(200, json={"DEPARTMENT": [{"ID": 12, "Name": "Finance"}], "OTHERSEPARATION": [{"ID": 44, "Name": "Better Opportunity"}]})
    _synced(engine)
    with session_scope(engine) as s:
        emp.import_rows(s, emp.read_master_file("m.xlsx", build_master_xlsx()), "t")
        out = sync_lookups(s, "t", client=_client(handler))
        assert out.status == "SUCCESS" and s.query(PocketLookup).filter_by(field="DEPARTMENT").one().item_id == "12"
        gaps = lookup_gaps(s)
    assert gaps and all(g["field"] == "DEPARTMENT" and g["value"].casefold() != "finance" for g in gaps)
    with session_scope(engine) as s:                       # a value no longer returned is kept with missing_since
        sync_lookups(s, "t", client=_client(lambda r: httpx.Response(200, json={"1": "Staff"} if "GetCategories" in r.url.path
                                                                        else {"DEPARTMENT": [{"ID": 12, "Name": "Finance"}]})))
        assert s.query(PocketLookup).filter_by(name="Worker").one().missing_since is not None


def test_salary_refresh_stores_figures_per_month_without_bank_data(engine):
    _synced(engine)
    calls = []

    def handler(r):
        calls.append(r.url.params["employeeCode"])
        return httpx.Response(200, json=[] if r.url.params["employeeCode"] == "HO0002" else [{"NetPay": 54200, "Gross": 65000, "TD": 10800}])
    with session_scope(engine) as s:
        out = refresh_salaries(s, "t", client=_client(handler), pause=0, today=date(2026, 11, 28))
        assert out.status == "SUCCESS" and out.records_inserted == 3 and sorted(calls) == ["HO0001", "HO0002", "HO0016"]
        a = s.query(PocketSalary).filter_by(employee_code="HO0001").one()
        assert (float(a.net_pay), float(a.gross), float(a.total_deductions), a.fetch_month) == (54200, 65000, 10800, "2026-11")
        assert s.query(PocketSalary).filter_by(employee_code="HO0002").one().has_payroll is False
    with session_scope(engine) as s:
        out = refresh_salaries(s, "t", ["HO0001"], client=_client(lambda r: httpx.Response(401)), pause=0, today=date(2026, 11, 28))
        assert out.status == "FAILED" and out.error_kind == "AUTH_FAILED"
    cols = set(PocketSalary.__table__.columns.keys())
    assert not cols & {"bank_account", "ifsc", "pan", "address", "mobile", "password"}


# ------------------------------------------------------------------ API and permissions
def test_salary_and_expenses_need_view_payroll_and_are_audited(settings, engine, make_user, monkeypatch):
    from database.models.audit import UserActivityLog
    from tests.conftest import TEST_PASSWORD
    from tests.integration.test_api import H

    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    assert Perm.VIEW_PAYROLL.value == "VIEW_PAYROLL"
    _synced(engine)
    with session_scope(engine) as s:
        refresh_salaries(s, "t", ["HO0001"], client=_json([{"NetPay": 1000, "Gross": 1200, "TD": 200}]), pause=0)
    make_user("hr1", ["HR"])
    make_user("adm", ["ADMIN"])
    app = create_app(settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "local"})}), engine)
    with TestClient(app, base_url="http://localhost") as c:
        assert c.post("/api/v1/auth/login", json={"username": "hr1", "password": TEST_PASSWORD}, headers=H).status_code == 200
        assert c.get("/api/v1/payroll/salaries").status_code == 403
        assert c.get("/api/v1/reports/expenses").status_code == 403
        slugs = {p["slug"] for p in c.get("/api/v1/auth/me").json()["navigation"]}
        assert "payroll-salary" not in slugs and "expenses" not in slugs and "timesheets" in slugs
    with TestClient(app, base_url="http://localhost") as c:
        assert c.post("/api/v1/auth/login", json={"username": "adm", "password": TEST_PASSWORD}, headers=H).status_code == 200
        body = c.get("/api/v1/payroll/salaries").json()
        assert body["with_payroll"] == 1 and body["totals"]["gross"] == 1200 and body["by_department"][0]["department"] == "Finance"
        assert c.post("/api/v1/payroll/salaries/refresh", json={"codes": ["NOPE1"]}, headers=H).status_code == 422
    with session_scope(engine) as s:
        acts = [a.action for a in s.query(UserActivityLog)]
    assert "PAYROLL_SALARY_VIEW" in acts


def test_live_reports_pass_rows_through_and_report_errors_by_kind(settings, engine, monkeypatch):
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    answers = {"GetManagerTimesheetReport": [{"employeeCode": "HO0001", "projectName": "Payroll Revamp", "hoursTime": "08:30", "status": "Approved"},
                                             {"employeeCode": "HO0002", "projectName": "Payroll Revamp", "hoursTime": "01:15", "status": "Pending"}],
               "GetProjectMasterDetails": [{"projectCode": "PRJ-001", "projectName": "Payroll Revamp", "progressPercent": 42.5}],
               "GetClientDetails": [{"clientCode": "CL-01", "clientName": "Acme Ltd", "status": "1"}]}
    sent = []

    def fake_get_json(self, url, **kw):
        sent.append((url.rsplit("/", 1)[-1], kw.get("params")))
        name = url.rsplit("/", 1)[-1]
        if name == "GetClientDetails" and kw.get("params") == {"status": "boom"}:
            from integrations.pockethrms.errors import PocketHRMSServerError
            raise PocketHRMSServerError("x")
        return answers[name]
    monkeypatch.setattr(PocketHRMSClient, "_get_json", fake_get_json)
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "none"})})
    with TestClient(create_app(local, engine), base_url="http://localhost") as c:
        ts = c.get("/api/v1/reports/timesheets", params={"from_date": "2026-11-01", "to_date": "2026-11-28"}).json()
        too_long = c.get("/api/v1/reports/timesheets", params={"from_date": "2026-01-01", "to_date": "2026-11-28"})
        pj = c.get("/api/v1/reports/projects").json()
        cl = c.get("/api/v1/reports/clients").json()
    assert ts["total"] == 2 and ts["hours_by_project"] == [{"project": "Payroll Revamp", "hours": 9.75}]
    assert "hoursTime" in ts["columns"] and too_long.status_code == 422
    assert sent[0][1]["fromDate"] == "01/11/2026" and sent[0][1]["toDate"] == "28/11/2026"
    assert pj["rows"][0]["progressPercent"] == 42.5 and cl["columns"] == ["clientCode", "clientName", "status"]


def test_scheduled_tick_includes_reporting_lines_and_lookups(settings, engine, monkeypatch):
    from datetime import datetime, timezone

    from integrations.pockethrms import autosync

    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    real_init = PocketHRMSClient.__init__

    def handler(r):
        p = r.url.path
        if "GetEmployeeMasterfiltered" in p:
            return httpx.Response(200, json=EMPS)
        if "GetEmployeeMasterSP" in p:
            return httpx.Response(200, json=[{"CODE": "HO0001", "POCKETREPORTINGMANAGER": "HO0016"}])
        if "GetCategories" in p:
            return httpx.Response(200, json={"1": "Staff"})
        if "GetComboValues" in p:
            return httpx.Response(200, json={"DEPARTMENT": [{"ID": 1, "Name": "Finance"}]})
        return httpx.Response(200, json=[])
    monkeypatch.setattr(PocketHRMSClient, "__init__", lambda self, *a, **k: real_init(
        self, auth=AuthenticationManager(token="unit-test-token"), backoff_seconds=0.0, transport=httpx.MockTransport(handler)))
    out = autosync.run_scheduled(settings, engine, now=datetime(2026, 11, 13, 6, 30, tzinfo=timezone.utc))
    assert out["reporting_lines"] == "SUCCESS" and out["lookups"] == "SUCCESS"
    with session_scope(engine) as s:
        assert {r.sync_type for r in s.query(PocketSyncRun)} >= {"REPORTING_LINES", "LOOKUPS"}
        assert "SALARY" not in {r.sync_type for r in s.query(PocketSyncRun)}           # never scheduled
