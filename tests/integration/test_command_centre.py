"""Command Centre and Sync Centre: every number comes from the real Module 1 / 2 / 3 pipelines (synthetic data), drill-downs
return the people behind each number, and the Bizom three-report completeness is reported."""

from __future__ import annotations

from datetime import date

import httpx
from fastapi.testclient import TestClient

from api.main import CSRF_HEADER, create_app
from daily import service as m1
from database.connection import session_scope
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.client import PocketHRMSClient
from integrations.pockethrms.sync import sync_attendance, sync_employees
from sales import service as m2
from tests.integration.test_daily import CASES, summary_file
from tests.integration.test_sales import attendance_csv, calls_csv, eod_csv, staffed  # noqa: F401 (fixture)

H = {CSRF_HEADER: "1"}


def pocket(emp_rows, att_rows=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if "GetEmployeeMasterfiltered" in str(request.url):
            return httpx.Response(200, json=emp_rows)
        return httpx.Response(200, json=att_rows or [])

    return PocketHRMSClient(auth=AuthenticationManager(token="unit-test-token"), transport=httpx.MockTransport(handler),
                            backoff_seconds=0.0)


EMPLOYEES = [{"Code": "E1", "FName": "Present OnTime", "Department": "IT", "Category": "Head Office", "Location": "HO Delhi",
              "HOD": "Amit Anand", "EmpStatus": "Live"},
             {"Code": "E5", "FName": "No Punch Shift", "Department": "Production", "Category": "Plant", "Location": "Rudrapur",
              "HOD": "Sunil Kumar", "EmpStatus": "Live"},
             {"Code": "SL00001", "FName": "Asha Field", "Department": "Sales", "Category": "Sales", "Location": "Delhi",
              "HOD": "Hod One", "EmpStatus": "Live"},
             {"Code": "SL00002", "FName": "Bina Late", "Department": "Sales", "Category": "Sales", "Location": "Delhi",
              "HOD": "Hod One", "EmpStatus": "Resignation"}]
PUNCHES = [{"EmployeeCode": "E1", "EmployeeName": "x", "Date": "13/11/2026", "InTime": "09:10", "OutTime": "18:30", "EarlyTime": "-",
            "LateTime": "-", "TotalWorkingHrs": "09:20", "OTHours": "-", "NormalWorkingHours": "09:20", "NormalWorkingHoursWOHO": "-"},
           {"EmployeeCode": "E5", "EmployeeName": "x", "Date": "13/11/2026", "InTime": "09:10", "OutTime": "Unswiped", "EarlyTime": "-",
            "LateTime": "-", "TotalWorkingHrs": "-", "OTHours": "-", "NormalWorkingHours": "-", "NormalWorkingHoursWOHO": "-"},
           {"EmployeeCode": "GHOST1", "EmployeeName": "x", "Date": "13/11/2026", "InTime": "-", "OutTime": "-", "EarlyTime": "-",
            "LateTime": "-", "TotalWorkingHrs": "-", "OTHours": "-", "NormalWorkingHours": "-", "NormalWorkingHoursWOHO": "-"}]


def app_client(settings, engine):
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "none"})})
    return TestClient(create_app(local, engine), base_url="http://localhost")


def test_empty_installation_is_reported_honestly(settings, engine):
    with app_client(settings, engine) as c:
        body = c.get("/api/v1/command-centre").json()
    assert body["attendance"] is None and body["punches"] is None and body["sales"]["latest"] is None
    assert body["workforce"]["synced"] is False and body["workforce"]["total"] == 0
    mods = {m["module"]: m for m in body["modules"]}
    assert mods["M4"]["status"] == "pending" and "Pending configuration" in mods["M4"]["detail"]
    assert mods["M1"]["detail"] == "No day processed yet"
    assert body["attention"] == []                                   # nothing invented


def test_numbers_and_drilldowns_come_from_the_real_pipelines(settings, staffed, monkeypatch):
    engine = staffed
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    with session_scope(engine) as s:
        m1.upload_files_and_send(s, settings, [("AttendanceSummary.xlsx", summary_file(CASES))], "tester")
        sync_employees(s, "t", client=pocket(EMPLOYEES))
        sync_attendance(s, date(2026, 11, 13), date(2026, 11, 13), "t", client=pocket(EMPLOYEES, PUNCHES))
        m2.process(s, [("att.csv", attendance_csv())], "tester")                     # report 20447 only
    with app_client(settings, engine) as c:
        body = c.get("/api/v1/command-centre").json()
        a = body["attendance"]
        assert a["date"] == "2026-11-13" and a["absent"] == 1 and a["missing_punch"] == 1 and a["late"] == 1
        assert a["half_day"] == 1 and a["leave"] == 1 and a["on_duty"] == 1 and a["source"].startswith("Module 1")
        w = body["workforce"]
        assert (w["total"], w["active"], w["inactive"]) == (4, 3, 1)
        assert {"name": "Sales", "count": 1} in w["by_category"]
        p = body["punches"]
        assert (p["records"], p["both_punches"], p["single_punch"], p["no_punch"], p["unmatched"]) == (3, 1, 1, 1, 1)
        sl = body["sales"]
        assert sl["sales_workforce_pocket"] == 1 and sl["latest"]["missing_reports"] == ["4218", "6472"]
        assert sl["latest"]["complete"] is False
        keys = {i["key"]: i for i in body["attention"]}
        assert keys["bizom_incomplete"]["count"] == 2 and keys["bizom_incomplete"]["severity"] == "fail"
        assert keys["pocket_unmatched"]["count"] == 1
        assert keys["m1_absent"]["link"].startswith("/insights?date=2026-11-13")
        for item in body["attention"]:                                 # every insight is explained and traceable
            assert item["source"] and item["rule"] and item["link"]
        assert {m["module"]: m["status"] for m in body["modules"]}["M2"] == "warn"

        absent = c.get("/api/v1/command-centre/attendance", params={"status": "ABSENT"}).json()
        assert [r["code"] for r in absent["rows"]] == ["E5"] and absent["date"] == "2026-11-13"
        assert [r["code"] for r in c.get("/api/v1/command-centre/attendance", params={"flag": "LATE"}).json()["rows"]] == ["E2"]
        assert c.get("/api/v1/command-centre/attendance", params={"status": "BOGUS"}).status_code == 422
        plant = c.get("/api/v1/command-centre/workforce", params={"category": "Plant"}).json()
        assert [r["code"] for r in plant["rows"]] == ["E5"]
        inactive = c.get("/api/v1/command-centre/workforce", params={"state": "inactive"}).json()
        assert [r["code"] for r in inactive["rows"]] == ["SL00002"]
        conflicts = c.get("/api/v1/command-centre/conflicts").json()
        assert conflicts["total"] >= 1 and all(r["detail"] and r["kind"] for r in conflicts["rows"])

    with session_scope(engine) as s:                                     # now all three Bizom reports
        m2.process(s, [("att.csv", attendance_csv()), ("eod.csv", eod_csv()), ("calls.csv", calls_csv())], "tester", replace=True)
    with app_client(settings, engine) as c:
        sl = c.get("/api/v1/command-centre").json()["sales"]["latest"]
        assert sl["complete"] is True and sl["missing_reports"] == []


def test_sync_centre_shows_status_next_run_and_history(settings, engine, monkeypatch):
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    with session_scope(engine) as s:
        sync_employees(s, "t", client=pocket(EMPLOYEES))
    with app_client(settings, engine) as c:
        body = c.get("/api/v1/sync-centre").json()
    emp = body["apis"]["employees"]
    assert emp["status"] == "SUCCESS" and emp["last_success"]["fetched"] == 4 and emp["last_success"]["inserted"] == 4
    assert emp["next_due"] and emp["last_success"]["seconds"] is not None
    assert body["apis"]["attendance"]["status"] == "NEVER_RUN"
    assert body["history"][0]["status"] == "SUCCESS" and "every 15 min" in body["schedule"]


def test_command_centre_requires_sign_in(settings, engine, tmp_path):
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "local"})})
    with TestClient(create_app(local, engine, frontend_dist=tmp_path / "x")) as c:
        for path in ("/api/v1/command-centre", "/api/v1/command-centre/attendance", "/api/v1/command-centre/workforce",
                     "/api/v1/command-centre/conflicts", "/api/v1/sync-centre", "/api/v1/users"):
            assert c.get(path).status_code == 401, path


def test_pipeline_explains_each_morning_stage(settings, engine):
    from command_centre import service as cc
    from database.models.daily import JobRun

    with session_scope(engine) as s:
        stages = {p["key"]: p for p in cc.pipeline(s, None, cc.sales_summary(s), cc.sync_status(s, False), date(2026, 12, 3))}
    assert list(stages) == ["sync", "ho_job", "emails", "sales", "month"]
    assert stages["sync"]["status"] == "pending" and stages["sync"]["action"] == "pocket_sync_all"
    assert stages["ho_job"]["status"] == "warn" and stages["emails"]["status"] == "ok" and stages["emails"]["count"] == 0
    assert stages["month"]["status"] == "pending" and stages["month"]["month"] == "2026-11"   # first days of the month

    with session_scope(engine) as s:                                     # the failure HR sees in production
        s.add(JobRun(job="DAILY", target="2026-12-01", trigger="SCHEDULED", status="FAILED", started_by="scheduler",
                     error="No Pocket HRMS Attendance Summary for 01-Dec-2026 in the inbox."))
    with session_scope(engine) as s:
        stages = {p["key"]: p for p in cc.pipeline(s, None, cc.sales_summary(s), cc.sync_status(s, False), date(2026, 12, 9))}
    job = stages["ho_job"]
    assert job["status"] == "fail" and "API mode" in job["detail"] and job["link"] == "/api-mode" and job["api_mode"] is False
    assert stages["month"]["status"] == "warn" and stages["month"]["action"] == "ho_month_end"


def test_day_picker_shows_the_latest_day_on_or_before_the_date(settings, staffed):
    engine = staffed
    with session_scope(engine) as s:
        m1.upload_files_and_send(s, settings, [("AttendanceSummary.xlsx", summary_file(CASES))], "tester")
    with app_client(settings, engine) as c:
        body = c.get("/api/v1/command-centre").json()
        assert body["days"]["ho"] == ["2026-11-13"] and body["selected_day"] is None and len(body["pipeline"]) == 5
        assert c.get("/api/v1/command-centre", params={"date": "2026-11-20"}).json()["attendance"]["date"] == "2026-11-13"
        before = c.get("/api/v1/command-centre", params={"date": "2026-11-12"}).json()
        assert before["attendance"] is None and before["selected_day"] == "2026-11-12"
        assert c.get("/api/v1/command-centre", params={"date": "not-a-day"}).status_code == 422
