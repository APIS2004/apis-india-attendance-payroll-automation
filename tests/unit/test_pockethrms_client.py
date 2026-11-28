"""Unit tests for the centralized Pocket HRMS client, auth manager, error classification, and validators."""

from __future__ import annotations

import json
from datetime import date

import httpx
import pytest

from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.client import PocketHRMSClient
from integrations.pockethrms.errors import (
    PocketHRMSAuthError,
    PocketHRMSEmptyResponseError,
    PocketHRMSForbiddenError,
    PocketHRMSInvalidResponseError,
    PocketHRMSNetworkError,
    PocketHRMSServerError,
    PocketHRMSTimeoutError,
)


def _client(handler, token: str = "secret-test-token", **kwargs) -> PocketHRMSClient:
    return PocketHRMSClient(
        auth=AuthenticationManager(token=token),
        transport=httpx.MockTransport(handler),
        backoff_seconds=0.0,
        **kwargs,
    )


def test_auth_manager_never_exposes_token_and_uses_raw_header(monkeypatch):
    monkeypatch.delenv("POCKET_HRMS_AUTH_TOKEN", raising=False)
    missing = AuthenticationManager(env={})
    assert not missing.is_configured
    with pytest.raises(PocketHRMSAuthError):
        missing.headers()

    mgr = AuthenticationManager(token="tok_super_secret_123")
    assert mgr.is_configured
    assert mgr.headers() == {"Authorization": "tok_super_secret_123"}
    assert "tok_super_secret_123" not in repr(mgr)
    assert "tok_super_secret_123" not in str(mgr)
    assert mgr.redact("failed with tok_super_secret_123 in header") == "failed with [REDACTED] in header"


def test_employee_master_success_dedup_and_partial_skip():
    captured_headers = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.update(dict(request.headers))
        return httpx.Response(
            200,
            json=[
                {
                    "Code": "e001",
                    "FName": "Asha",
                    "MName": None,
                    "LName": "Verma",
                    "Company": "APIS INDIA LTD",
                    "Category": "Head Office",
                    "Department": "Information Technology",
                    "Designation": "Analyst",
                    "Grade": "M2",
                    "Branch": None,
                    "Location": "HO Delhi",
                    "City": "New Delhi",
                    "State": "Delhi",
                    "CostCentre": "IT",
                    "HOD": "Amit Anand",
                    "EmpStatus": "Live",
                    "DateOfJoining": "2024-01-15T00:00:00",
                    "ConfirmationDate": "2024-07-15T00:00:00",
                    "ResignationDate": None,
                    "LastWorkingDate": None,
                    "Email": "asha@example.com",
                },
                # Case-only duplicate: inactive vs Live -> Live must win
                {"Code": "SL00157", "FName": "Rohan", "EmpStatus": "Resignation", "DateOfJoining": "2017-03-08T00:00:00"},
                {"Code": "sl00157", "FName": "Rohan", "EmpStatus": "Live", "Department": "Sales", "DateOfJoining": "2022-05-01T00:00:00"},
                # Partial record missing Code -> skipped
                {"Code": "", "FName": "Missing Code", "EmpStatus": "Live"},
            ],
        )

    batch = _client(handler).employees.fetch_all()
    assert captured_headers["authorization"] == "secret-test-token"
    assert "Code" in captured_headers["employeefields"]
    assert batch.total_raw == 4
    assert batch.duplicates_skipped == 1
    assert batch.partial_skipped == 1
    assert [r.code for r in batch.records] == ["E001", "SL00157"]
    assert batch.records[0].name == "Asha Verma"
    assert batch.records[0].is_active is True
    assert batch.records[1].emp_status == "Live"
    assert batch.records[1].department == "Sales"


def test_attendance_success_and_punch_classification():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["FromDate"] == "2026-11-26"
        assert request.url.params["ToDate"] == "2026-11-26"
        return httpx.Response(
            200,
            json=[
                {
                    "EmployeeCode": "E001",
                    "EmployeeName": "Asha Verma",
                    "Designation": "Analyst",
                    "Grade": "M2",
                    "Date": "26/11/2026",
                    "InTime": "09:45",
                    "OutTime": "18:30",
                    "EarlyTime": "-",
                    "LateTime": "00:15",
                    "TotalWorkingHrs": "08:45",
                    "OTHours": "-",
                    "NormalWorkingHours": "08:00",
                    "NormalWorkingHoursWOHO": "-",
                },
                {
                    "EmployeeCode": "E002",
                    "EmployeeName": "Bimal",
                    "Designation": "-",
                    "Grade": "-",
                    "Date": "26/11/2026",
                    "InTime": "10:00",
                    "OutTime": "Unswiped",
                    "EarlyTime": "-",
                    "LateTime": "-",
                    "TotalWorkingHrs": "-",
                    "OTHours": "-",
                    "NormalWorkingHours": "-",
                    "NormalWorkingHoursWOHO": "-",
                },
                {
                    "EmployeeCode": "E003",
                    "EmployeeName": "Charu",
                    "Designation": "Exec",
                    "Grade": "O1",
                    "Date": "26/11/2026",
                    "InTime": "-",
                    "OutTime": "-",
                    "EarlyTime": "-",
                    "LateTime": "-",
                    "TotalWorkingHrs": "-",
                    "OTHours": "-",
                    "NormalWorkingHours": "-",
                    "NormalWorkingHoursWOHO": "-",
                },
                # Partial row with bad date -> skipped
                {"EmployeeCode": "E004", "Date": "bad-date"},
            ],
        )

    batch = _client(handler).attendance.fetch(date(2026, 11, 26), date(2026, 11, 26))
    assert batch.partial_skipped == 1
    assert len(batch.records) == 3
    assert batch.records[0].punch_state == "PUNCHED"
    assert batch.records[0].in_time == "09:45"
    assert batch.records[0].total_working_hrs == "08:45"
    assert batch.records[1].punch_state == "SINGLE_PUNCH_OUT_MISSING"
    assert batch.records[1].out_time is None
    assert batch.records[1].out_raw == "Unswiped"
    assert batch.records[2].punch_state == "NO_PUNCH"


@pytest.mark.parametrize(
    ("status_code", "body", "exc_cls"),
    [
        (401, {"message": "Unauthorized"}, PocketHRMSAuthError),
        (400, {"success": False, "message": "Authorization is required."}, PocketHRMSAuthError),
        (403, {"message": "Forbidden"}, PocketHRMSForbiddenError),
        (400, {"success": False, "message": "EmployeeFields header is required"}, PocketHRMSInvalidResponseError),
        (500, None, PocketHRMSServerError),
    ],
)
def test_http_error_classification_and_redaction(status_code, body, exc_cls):
    def handler(_: httpx.Request) -> httpx.Response:
        if body is None:
            return httpx.Response(status_code, text="error secret-test-token leaked")
        return httpx.Response(status_code, json=body)

    with pytest.raises(exc_cls) as exc:
        _client(handler).employees.fetch_all()
    assert "secret-test-token" not in str(exc.value)


def test_empty_employee_list_rejected():
    with pytest.raises(PocketHRMSEmptyResponseError):
        _client(lambda _: httpx.Response(200, json=[])).employees.fetch_all()


def test_invalid_json_and_wrong_shape_rejected():
    with pytest.raises(PocketHRMSInvalidResponseError):
        _client(lambda _: httpx.Response(200, text="<html>not json</html>")).employees.fetch_all()

    with pytest.raises(PocketHRMSInvalidResponseError):
        _client(lambda _: httpx.Response(200, json={"unexpected": "dict"})).attendance.fetch(
            date(2026, 11, 26), date(2026, 11, 26)
        )


def test_timeout_and_network_retries():
    calls = 0

    def timeout_handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("timed out")

    with pytest.raises(PocketHRMSTimeoutError):
        _client(timeout_handler, max_retries=2).employees.fetch_all()
    assert calls == 3

    calls = 0

    def flaky_handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("network down")
        return httpx.Response(200, json=[{"Code": "E001", "FName": "Asha", "EmpStatus": "Live"}])

    batch = _client(flaky_handler, max_retries=1).employees.fetch_all()
    assert calls == 2
    assert len(batch.records) == 1

    def always_down(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    with pytest.raises(PocketHRMSNetworkError):
        _client(always_down, max_retries=0).employees.fetch_all()
