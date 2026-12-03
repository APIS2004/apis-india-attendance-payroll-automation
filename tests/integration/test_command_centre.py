"""Command Centre and Sync Centre: every number comes from the real Module 1 / 2 / 3 pipelines (synthetic data), drill-downs
return the people behind each number, and the Bizom three-report completeness is reported."""

from __future__ import annotations

from datetime import date, timedelta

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
    assert body["history"][0]["status"] == "SUCCESS" and "every 10 min" in body["schedule"]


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


def test_live_today_comes_straight_from_pocket_hrms(settings, engine, monkeypatch):
    from command_centre import live

    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    day = date(2026, 11, 13)
    with session_scope(engine) as s:
        sync_employees(s, "t", client=pocket(EMPLOYEES))
        sync_attendance(s, day, day, "t", client=pocket(EMPLOYEES, PUNCHES))
    with session_scope(engine) as s:
        body = live.live_today(s, day, "11:00")                       # Head Office and Plant by default
        assert body["is_today"] and body["expected"] == 2
        assert body["counts"]["left"] == 1 and body["counts"]["in_office"] == 1 and body["counts"]["not_in"] == 0
        assert body["present_pct"] == 100.0 and body["late"] == 0 and body["median_in"] == "09:10"
        assert {g["name"] for g in body["groups"]} == {"HO Delhi", "Rudrapur"}
        assert sum(a["count"] for a in body["arrivals"]) == 2
        bins = {a["label"]: a for a in body["arrivals"]}                # half-hour bins, flagged late after the limit
        assert bins["09:00"]["count"] == 2 and not bins["09:00"]["late"] and bins["11:00"]["late"] and len(bins) == 10
        assert live.live_people(s, day, "11:00", arrived="09:00")["total"] == 2
        assert live.live_people(s, day, "11:00", arrived="08:30")["total"] == 0
        everyone = live.live_today(s, day, "09:00", None)
        assert everyone["expected"] == 3 and everyone["counts"]["not_in"] == 1 and everyone["late"] == 2
        later = live.live_today(s, day + timedelta(days=3), "11:00")   # no data for that day yet: the latest day is shown
        assert later["date"] == "2026-11-13" and later["is_today"] is False
        people = live.live_people(s, day, "11:00", state="in_office")
        assert [r["code"] for r in people["rows"]] == ["E5"] and people["rows"][0]["status"] == "In office now"
    with app_client(settings, engine) as c:
        r = c.get("/api/v1/command-centre/live", params={"category": "all", "group": "department"}).json()
        assert r["group"] == "department" and r["expected"] == 3
        assert c.get("/api/v1/command-centre/live", params={"group": "salary"}).status_code == 422
        assert c.get("/api/v1/command-centre/live/people", params={"state": "not_in", "category": "all"}).json()["total"] == 1
        assert c.get("/api/v1/command-centre/live/people", params={"arrived": "noon-ish"}).status_code == 422


def test_people_events_from_the_employee_master(settings, engine, monkeypatch):
    from command_centre import live
    from database.models.staff import PocketEmployee, PocketHoliday
    from sqlalchemy import select

    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    today = date(2026, 12, 3)
    with session_scope(engine) as s:
        sync_employees(s, "t", client=pocket(EMPLOYEES))
    with session_scope(engine) as s:
        e = {x.code: x for x in s.scalars(select(PocketEmployee))}
        e["E1"].date_of_joining = date(2026, 11, 20)                  # joined 13 days ago
        e["E5"].date_of_joining = date(2019, 12, 6)                   # 7th work anniversary in 3 days
        e["E5"].resignation_date, e["E5"].last_working_date = date(2026, 11, 25), date(2026, 12, 24)
        e["SL00002"].last_working_date = date(2026, 11, 30)           # left
        for loc in ("HO Delhi", "Rudrapur"):
            s.add(PocketHoliday(year=2026, location=loc, holiday_date=date(2026, 12, 25), name="Christmas", is_optional=False))
    with session_scope(engine) as s:
        ev = live.people_events(s, today)
    assert [j["code"] for j in ev["joiners"]] == ["E1"]
    assert [l["code"] for l in ev["leavers"]] == ["SL00002"]
    assert [n["code"] for n in ev["notice"]] == ["E5"] and ev["notice"][0]["last_day"] == "2026-12-24"
    assert ev["anniversaries"][0]["code"] == "E5" and ev["anniversaries"][0]["years"] == 7
    assert ev["holidays"][0]["name"] == "Christmas" and ev["holidays"][0]["locations"] == ["HO Delhi", "Rudrapur"]
    assert ev["holidays"][0]["days_away"] == 22


def test_auto_sync_loop_survives_a_busy_lock_and_errors(settings, engine, monkeypatch):
    from daily.jobs import JobLocked
    from integrations.pockethrms import autoloop

    def busy(*a, **k):
        raise JobLocked("another sync is running")

    def broken(*a, **k):
        raise RuntimeError("network")

    assert autoloop.SyncLoop(settings, engine, 10, tick=busy).tick() == "locked"
    assert autoloop.SyncLoop(settings, engine, 10, tick=broken).tick() == "error"
    assert autoloop.SyncLoop(settings, engine, 10, tick=lambda *a, **k: {"attendance": "SUCCESS"}).tick() == {"attendance": "SUCCESS"}
    monkeypatch.delenv("POCKET_HRMS_AUTH_TOKEN", raising=False)
    assert autoloop.start(settings, engine) is None                   # no token: nothing starts
    off = settings.model_copy(update={"jobs": settings.jobs.model_copy(update={"pocket_sync_minutes": 0})})
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    assert autoloop.start(off, engine) is None                        # switched off
    assert settings.jobs.pocket_sync_minutes == 10                    # the default: every 10 minutes


def test_sync_now_takes_yesterday_and_today(settings, engine, monkeypatch):
    """"Sync now" on the Command Centre (POST /staff/sync with no dates) must bring this morning's punches, not only
    yesterday's: production had no data for the current day because the button asked for yesterday alone."""
    import api.routers.staff as staff
    from integrations.pockethrms.sync import SyncOutcome

    seen = []

    def fake(kind):
        def run(db, *args, **kwargs):
            seen.append((kind, args[:2]))
            return SyncOutcome(run_id=1, sync_type=kind.upper(), status="SUCCESS", records_fetched=0, records_inserted=0,
                               records_updated=0, records_unchanged=0, duplicates_skipped=0, partial_skipped=0, unmatched_count=0)
        return run

    monkeypatch.setattr(staff, "sync_employees", fake("employees"))
    monkeypatch.setattr(staff, "sync_attendance", fake("attendance"))
    monkeypatch.setattr(staff, "sync_day_status", fake("day_status"))
    today = staff.datetime.now(staff._IST).date()
    with app_client(settings, engine) as c:
        assert c.post("/api/v1/staff/sync", json={}, headers=H).json()["status"] == "SUCCESS"
        window = {k: a for k, a in seen if k != "employees"}
        assert window == {"attendance": (today - timedelta(days=1), today), "day_status": (today - timedelta(days=1), today)}
        seen.clear()
        c.post("/api/v1/staff/sync", json={"from_date": "2026-11-13", "to_date": "2026-11-13"}, headers=H)
        assert {k: a for k, a in seen if k != "employees"}["attendance"] == (date(2026, 11, 13), date(2026, 11, 13))
