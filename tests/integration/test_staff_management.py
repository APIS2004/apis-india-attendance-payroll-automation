"""Integration tests for Pocket HRMS synchronization, Staff & Employee Management APIs, and RBAC."""

from __future__ import annotations

from datetime import date

import httpx
from fastapi.testclient import TestClient

from api.main import CSRF_HEADER, create_app
from database.connection import session_scope
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.client import PocketHRMSClient
from integrations.pockethrms.sync import sync_attendance, sync_employees
from tests.conftest import TEST_PASSWORD

H = {CSRF_HEADER: "1"}


def _mock_client(emp_rows: list[dict], att_rows: list[dict] | None = None, *, fail_emp: bool = False) -> PocketHRMSClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if "GetEmployeeMasterfiltered" in str(request.url):
            if fail_emp:
                return httpx.Response(500, text="upstream down")
            return httpx.Response(200, json=emp_rows)
        if "GetAttendanceAPI" in str(request.url):
            return httpx.Response(200, json=att_rows or [])
        return httpx.Response(404)

    return PocketHRMSClient(
        auth=AuthenticationManager(token="unit-test-token"),
        transport=httpx.MockTransport(handler),
        backoff_seconds=0.0,
    )


def test_sync_repeatable_preserves_history_and_handles_failures(engine):
    emp_v1 = [
        {
            "Code": "E001",
            "FName": "Asha Verma",
            "Department": "IT",
            "Designation": "Engineer",
            "Location": "HO Delhi",
            "HOD": "Amit Anand",
            "EmpStatus": "Live",
            "DateOfJoining": "2024-01-10T00:00:00",
        },
        {
            "Code": "E002",
            "FName": "Bimal Roy",
            "Department": "Finance",
            "Designation": "Manager",
            "Location": "HO Delhi",
            "HOD": "Vikas",
            "EmpStatus": "Resignation",
            "DateOfJoining": "2020-05-01T00:00:00",
        },
    ]

    # 1. Initial employee sync
    with session_scope(engine) as db:
        out1 = sync_employees(db, "tester", client=_mock_client(emp_v1))
        assert out1.status == "SUCCESS"
        assert out1.records_inserted == 2

    # 2. Repeat unchanged sync -> 0 inserted, 0 updated, 2 unchanged
    with session_scope(engine) as db:
        out2 = sync_employees(db, "tester", client=_mock_client(emp_v1))
        assert out2.records_unchanged == 2
        assert out2.records_updated == 0

    # 3. Attendance sync with 1 matched + 1 unmatched employee on 2026-11-25
    att_day1 = [
        {
            "EmployeeCode": "E001",
            "EmployeeName": "Asha Verma",
            "Date": "25/11/2026",
            "InTime": "09:30",
            "OutTime": "18:30",
            "TotalWorkingHrs": "09:00",
            "NormalWorkingHours": "08:00",
        },
        {
            "EmployeeCode": "E999",
            "EmployeeName": "New Hire",
            "Date": "25/11/2026",
            "InTime": "09:50",
            "OutTime": "Unswiped",
        },
    ]
    with session_scope(engine) as db:
        a1 = sync_attendance(db, date(2026, 11, 25), date(2026, 11, 25), "tester", client=_mock_client(emp_v1, att_day1))
        assert a1.status == "SUCCESS"
        assert a1.records_inserted == 2
        assert a1.unmatched_count == 1

    # 4. Sync different date (2026-11-26) -> preserves 2026-11-25 history
    att_day2 = [
        {
            "EmployeeCode": "E001",
            "EmployeeName": "Asha Verma",
            "Date": "26/11/2026",
            "InTime": "-",
            "OutTime": "-",
        },
    ]
    with session_scope(engine) as db:
        a2 = sync_attendance(db, date(2026, 11, 26), date(2026, 11, 26), "tester", client=_mock_client(emp_v1, att_day2))
        assert a2.records_inserted == 1

    # 5. Re-sync employee master with E999 added & E001 promoted, plus failed sync does not corrupt
    emp_v2 = [
        {**emp_v1[0], "Designation": "Senior Engineer"},
        emp_v1[1],
        {"Code": "E999", "FName": "New Hire", "Department": "Sales", "EmpStatus": "Live"},
    ]
    with session_scope(engine) as db:
        out_fail = sync_employees(db, "tester", client=_mock_client([], fail_emp=True))
        assert out_fail.status == "FAILED"
        assert out_fail.error_kind == "SERVER_ERROR"

        out3 = sync_employees(db, "tester", client=_mock_client(emp_v2))
        assert out3.status == "SUCCESS"
        assert out3.records_inserted == 1
        assert out3.records_updated == 1


def test_staff_api_endpoints_directory_profile_attendance_and_rbac(settings, engine, make_user, monkeypatch):
    # Ensure POCKET_HRMS_AUTH_TOKEN is set in env for token_configured check, and never leaked
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "secret-token-never-expose")
    make_user("hr.user", ["HR"])
    make_user("viewer.user", ["VIEWER"])

    emp_rows = [
        {
            "Code": "E001",
            "FName": "Asha Verma",
            "Company": "APIS INDIA LTD",
            "Category": "Head Office",
            "Department": "Information Technology",
            "Designation": "Software Engineer",
            "Grade": "M2",
            "Location": "HO Delhi",
            "HOD": "Amit Anand",
            "EmpStatus": "Live",
            "DateOfJoining": "2024-01-10T00:00:00",
            "Email": "asha@apisindia.com",
            "PersonalEmail": "private@gmail.com",
            "PhoneNo": "9999999999",
        },
        {
            "Code": "E002",
            "FName": "Bimal Roy",
            "Company": "APIS INDIA LTD",
            "Category": "Plant",
            "Department": "Production",
            "Designation": "Supervisor",
            "Location": "Rudrapur",
            "HOD": "Sunil Kumar",
            "EmpStatus": "Live",
            "DateOfJoining": "2023-03-01T00:00:00",
        },
        {
            "Code": "E003",
            "FName": "Former Staff",
            "Department": "Production",
            "Designation": "Operator",
            "Location": "Rudrapur",
            "HOD": "Sunil Kumar",
            "EmpStatus": "Resignation",
            "DateOfJoining": "2021-02-01T00:00:00",
        },
    ]
    att_rows = [
        {
            "EmployeeCode": "E001",
            "EmployeeName": "Asha Verma",
            "Date": "26/11/2026",
            "InTime": "09:40",
            "OutTime": "18:45",
            "LateTime": "00:10",
            "TotalWorkingHrs": "09:05",
            "NormalWorkingHours": "08:00",
        },
        {
            "EmployeeCode": "E900",
            "EmployeeName": "Unmatched Person",
            "Date": "26/11/2026",
            "InTime": "10:00",
            "OutTime": "-",
        },
    ]
    with session_scope(engine) as db:
        client = _mock_client(emp_rows, att_rows)
        assert sync_employees(db, "setup", client=client).status == "SUCCESS"
        assert sync_attendance(db, date(2026, 11, 26), date(2026, 11, 26), "setup", client=client).status == "SUCCESS"

    local_settings = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "local"})})
    app = create_app(local_settings, engine)

    # Unauthenticated blocked
    anon = TestClient(app)
    assert anon.get("/api/v1/staff/dashboard").status_code == 401

    # VIEWER can read dashboard/profile/attendance but gets 403 on sync
    vc = TestClient(app)
    assert vc.post("/api/v1/auth/login", json={"username": "viewer.user", "password": TEST_PASSWORD}, headers=H).status_code == 200
    assert vc.post("/api/v1/staff/sync/employees", headers=H).status_code == 403

    dash_r = vc.get("/api/v1/staff/dashboard?status=ACTIVE&department=Information+Technology")
    assert dash_r.status_code == 200
    dash = dash_r.json()
    assert "secret-token-never-expose" not in dash_r.text
    assert dash["kpis"]["total_employees"] == 3
    assert dash["kpis"]["active_employees"] == 2
    assert dash["kpis"]["inactive_employees"] == 1
    assert [e["code"] for e in dash["employees"]] == ["E001"]
    assert dash["sync"]["token_configured"] is True

    # Profile sections + PII exclusion
    prof_r = vc.get("/api/v1/staff/employees/E001?from_date=2026-11-26&to_date=2026-11-26")
    assert prof_r.status_code == 200
    prof = prof_r.json()
    assert "private@gmail.com" not in prof_r.text
    assert "9999999999" not in prof_r.text
    assert prof["employee_info"]["code"] == "E001"
    assert prof["organizational_info"]["department"] == "Information Technology"
    assert prof["reporting_structure"]["hod_name"] == "Amit Anand"
    assert prof["attendance_overview"]["summary"]["punched_days"] == 1

    # Missing employee returns 404
    assert vc.get("/api/v1/staff/employees/NOPE").status_code == 404

    # Attendance overview shows matched, unmatched, and missing active employee (E002)
    att_r = vc.get("/api/v1/staff/attendance?from_date=2026-11-26&to_date=2026-11-26")
    assert att_r.status_code == 200
    att = att_r.json()
    assert att["summary"]["unmatched"] == 1
    assert att["summary"]["missing_active_employees"] == 1
    assert [m["code"] for m in att["missing_employees"]] == ["E002"]
    assert [u["employee_code"] for u in att["unmatched_records"]] == ["E900"]

    # HR user can invoke sync (mocking PocketHRMSClient in router for test)
    hc = TestClient(app)
    assert hc.post("/api/v1/auth/login", json={"username": "hr.user", "password": TEST_PASSWORD}, headers=H).status_code == 200
    # Missing CSRF header blocked
    assert hc.post("/api/v1/staff/sync/employees").status_code == 403
