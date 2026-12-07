"""Phase P7b: gaps from the Command Centre brief - Administration (audit log), data-sync and data-quality reports,
location / reporting-manager attendance, Bizom file check before processing. Synthetic data only."""

from __future__ import annotations

import io
from datetime import date

import httpx
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from api.main import CSRF_HEADER, create_app
from api.navigation import ADMIN, PAGES, SECTIONS, SETTINGS
from daily import service as m1
from database.connection import session_scope
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.client import PocketHRMSClient
from integrations.pockethrms.sync import sync_attendance, sync_employees
from sales import service as m2
from tests.integration.test_daily import CASES, summary_file
from tests.integration.test_sales import D, attendance_csv, calls_csv, eod_csv, staffed  # noqa: F401 (fixture)

H = {CSRF_HEADER: "1"}
EMP = [{"Code": c, "FName": n, "Department": "IT", "Category": "Head Office", "Location": loc, "HOD": "H", "EmpStatus": "Live"}
       for c, n, loc in (("E1", "Present OnTime", "HO Delhi"), ("E2", "Late Arrival", "HO Delhi"), ("E3", "Left Early", "Rudrapur"),
                         ("SL00001", "Asha Field", "Delhi"))]


def _client(emp, att=None):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=emp if "GetEmployeeMasterfiltered" in str(request.url) else (att or []))
    return PocketHRMSClient(auth=AuthenticationManager(token="unit-test-token"), transport=httpx.MockTransport(handler), backoff_seconds=0.0)


def _app(settings, engine):
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "none"})})
    return TestClient(create_app(local, engine), base_url="http://localhost")


def test_navigation_sections_end_with_settings():
    assert SECTIONS[-1] == SETTINGS and len(SECTIONS) == 5 and ADMIN not in SECTIONS
    by = {p.slug: p.section for p in PAGES}
    assert by["settings"] == by["sales-settings"] == SETTINGS and by["analytics"] == "Reports"
    assert {p.section for p in PAGES} == set(SECTIONS)            # no empty section in the menu


def test_location_and_reporting_manager_attendance(settings, staffed, monkeypatch):  # noqa: F811
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    with session_scope(staffed) as s:
        m1.upload_files_and_send(s, settings, [("AttendanceSummary.xlsx", summary_file(CASES))], "tester")
    with _app(settings, staffed) as c:
        a = c.get("/api/v1/command-centre").json()["attendance"]
        assert a["by_location"] == [] and a["location_source"] is None            # no Pocket HRMS yet: nothing invented
        assert sum(r["employees"] for r in a["by_manager"]) == a["employees"] and a["manager_source"].startswith("Module 1")
    with session_scope(staffed) as s:
        sync_employees(s, "t", client=_client(EMP))
    with _app(settings, staffed) as c:
        a = c.get("/api/v1/command-centre").json()["attendance"]
        loc = {r["name"]: r for r in a["by_location"]}
        assert loc["HO Delhi"]["employees"] == 2 and loc["Rudrapur"]["employees"] == 1 and loc["Not in Pocket HRMS"]["employees"] == 6
        assert loc["HO Delhi"]["attendance_pct"] == 100.0                           # E1 present, E2 late = present
        assert sum(r["employees"] for r in a["by_location"]) == a["employees"]
        rows = c.get("/api/v1/command-centre/attendance", params={"location": "HO Delhi"}).json()["rows"]
        assert sorted(r["code"] for r in rows) == ["E1", "E2"]
        mgr = a["by_manager"][0]["name"]
        people = c.get("/api/v1/command-centre/attendance", params={"manager": mgr}).json()
        assert people["total"] == a["by_manager"][0]["employees"] and people["filter"]["manager"] == mgr


def test_audit_log_is_for_administrators(settings, staffed, tmp_path):  # noqa: F811
    with TestClient(create_app(settings, staffed, frontend_dist=tmp_path / "x")) as api:   # default: local operator (admin)
        api.post("/api/v1/sales/upload", headers=H, files=[("files", ("a.csv", attendance_csv(), "text/csv"))])
        import time
        for _ in range(50):
            body = api.get("/api/v1/admin/audit").json()
            if body["entries"]:
                break
            time.sleep(0.05)
        assert body["entries"][0]["action"] == "SALES_CHANGE" and "SALES_CHANGE" in body["actions"]
        assert api.get("/api/v1/admin/audit", params={"outcome": "SUCCESS", "limit": 1}).status_code == 200
        assert api.get("/api/v1/admin/audit", params={"outcome": "MAYBE"}).status_code == 422
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "local"})})
    with TestClient(create_app(local, staffed, frontend_dist=tmp_path / "x")) as c:
        assert c.get("/api/v1/admin/audit").status_code == 401


def test_sync_and_data_quality_reports(settings, staffed, monkeypatch):  # noqa: F811
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    with session_scope(staffed) as s:
        m1.upload_files_and_send(s, settings, [("AttendanceSummary.xlsx", summary_file(CASES))], "tester")
        sync_employees(s, "t", client=_client(EMP))
        sync_attendance(s, date(2026, 11, 13), date(2026, 11, 13), "t", client=_client(EMP, [
            {"EmployeeCode": "E1", "EmployeeName": "x", "Date": "13/11/2026", "InTime": "09:15", "OutTime": "18:30", "EarlyTime": "-",
             "LateTime": "-", "TotalWorkingHrs": "-", "OTHours": "-", "NormalWorkingHours": "-", "NormalWorkingHoursWOHO": "-"}]))
        m2.process(s, [("a.csv", attendance_csv()), ("e.csv", eod_csv())], "tester")          # 6472 missing
    with _app(settings, staffed) as c:
        sync = c.get("/api/v1/reports/sync").json()
        assert {t["api"] for t in sync["totals"]} == {"EMPLOYEES", "ATTENDANCE"} and len(sync["runs"]) == 2
        wb = load_workbook(io.BytesIO(c.get("/api/v1/reports/sync?format=xlsx").content))
        assert wb.sheetnames == ["Summary", "Runs"] and wb["Runs"].max_row == 3
        dq = c.get("/api/v1/reports/data-quality").json()
        areas = dq["by_area"]
        assert areas["Sales (Bizom) completeness"] == 1 and areas["Sales (Bizom) vs Pocket HRMS"] >= 1
        assert areas["Head Office punches vs Pocket HRMS API"] >= 1 and areas["Employee masters"] >= 1
        assert all(i["source"] and i["kind"] and i["detail"] for i in dq["items"]) and dq["total"] == sum(areas.values())
        assert "fraud" not in str(dq).lower()
        x = load_workbook(io.BytesIO(c.get("/api/v1/reports/data-quality?format=xlsx").content))
        assert x["Items"].max_row == dq["total"] + 1


def test_bizom_check_before_processing_saves_nothing(settings, staffed, tmp_path):  # noqa: F811
    with TestClient(create_app(settings, staffed, frontend_dist=tmp_path / "x")) as api:
        two = [("files", ("Attendancereport.csv", attendance_csv(), "text/csv")), ("files", ("EOD.csv", eod_csv(), "text/csv"))]
        r = api.post("/api/v1/sales/upload/check", headers=H, files=two).json()
        assert r["missing_reports"] == ["6472"] and r["complete"] is False and r["already_uploaded"] is None
        att = next(f for f in r["files"] if f["report_id"] == "20447")
        assert att["date"] == D and att["people"] == 9 and att["problems"] == []
        assert "Asha" not in str(r) and "9999999999" not in str(r)                    # no personal data
        bad = api.post("/api/v1/sales/upload/check", headers=H, files=[("files", ("x.csv", b"a,b\n1,2\n", "text/csv"))]).json()
        assert bad["files"][0]["problems"] and bad["complete"] is False
        assert api.get("/api/v1/sales/days").json() == []                              # nothing was saved
        three = two + [("files", ("Calls.csv", calls_csv(), "text/csv"))]
        assert api.post("/api/v1/sales/upload/check", headers=H, files=three).json()["complete"] is True
        assert api.post("/api/v1/sales/upload", headers=H, files=three).status_code == 200
        again = api.post("/api/v1/sales/upload/check", headers=H, files=three).json()
        assert again["already_uploaded"]["complete"] is True


def test_staff_attendance_list_is_capped_but_counts_are_complete(settings, staffed, monkeypatch):  # noqa: F811
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    att = [{"EmployeeCode": c, "EmployeeName": "x", "Date": "13/11/2026", "InTime": "09:00", "OutTime": "18:00", "EarlyTime": "-",
            "LateTime": "-", "TotalWorkingHrs": "-", "OTHours": "-", "NormalWorkingHours": "-", "NormalWorkingHoursWOHO": "-"}
           for c in ("E1", "E2", "E3")]
    with session_scope(staffed) as s:
        sync_employees(s, "t", client=_client(EMP))
        sync_attendance(s, date(2026, 11, 13), date(2026, 11, 13), "t", client=_client(EMP, att))
    with _app(settings, staffed) as c:
        p = {"from_date": "2026-11-13", "to_date": "2026-11-13"}
        full = c.get("/api/v1/staff/attendance", params=p).json()
        cut = c.get("/api/v1/staff/attendance", params={**p, "limit": 2}).json()
    assert full["records_truncated"] is False and len(full["records"]) == 3
    assert cut["records_truncated"] is True and len(cut["records"]) == 2 and cut["summary"]["total_records"] == 3
