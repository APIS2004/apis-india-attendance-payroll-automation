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
        assert keys["m1_absent"]["link"].startswith("/reports?from=2026-11-13&to=2026-11-13")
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
        d = date.fromisoformat(sl["date"])
        h = c.get("/api/v1/command-centre/module-history",
                  params={"module": "sales", "from": (d - timedelta(days=6)).isoformat(), "to": d.isoformat()}).json()
        assert [x["date"] for x in h["days"]] == [sl["date"]] and h["days"][0]["complete"] is True
        assert h["summary"]["complete_days"] == 1 and h["summary"]["attendance_pct"] == sl["attendance_pct"]
        assert c.get("/api/v1/command-centre", params={"sales_date": (d - timedelta(days=1)).isoformat()}).json()["sales"]["latest"] is None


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
        h = c.get("/api/v1/command-centre/module-history", params={"module": "ho", "from": "2026-11-01", "to": "2026-11-30"}).json()
        assert [d["date"] for d in h["days"]] == ["2026-11-13"] and h["summary"]["days"] == 1
        assert h["summary"]["attendance_pct"] == body["attendance"]["attendance_pct"] and h["days"][0]["absent"] == 1
        assert h["previous"]["from"] == "2026-10-02" and h["previous"]["days"] == 0 and h["previous"]["attendance_pct"] is None
        assert c.get("/api/v1/command-centre/module-history", params={"module": "payroll"}).status_code == 422
        assert c.get("/api/v1/command-centre/module-history", params={"module": "ho", "from": "2026-01-01", "to": "2026-11-30"}).status_code == 422
        assert c.get("/api/v1/command-centre/module-history", params={"module": "ho", "from": "2026-11-30", "to": "2026-11-01"}).status_code == 422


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
    assert ev["holidays"][0]["days_away"] == 22 and ev["holidays"][0]["weekday"] == "Fri"
    sm = ev["summary"]                                                 # SL00002 is inactive: 3 on the roll today
    assert (sm["headcount"], sm["joiners"], sm["leavers"], sm["net"], sm["notice"]) == (3, 1, 1, 0, 1)
    assert sm["start_headcount"] == 1 and sm["attrition_pct"] > 0      # only E5 was on the roll a month ago
    assert len(ev["monthly"]) == 12 and ev["monthly"][-1]["month"] == "2026-12" and ev["monthly"][-1]["partial"]
    nov = ev["monthly"][-2]
    assert (nov["month"], nov["joiners"], nov["leavers"], nov["partial"]) == ("2026-11", 1, 1, False)
    cats = {r["name"]: r for r in ev["by_category"]}
    assert cats["Head Office"]["joiners"] == 1 and cats["Sales"]["leavers"] == 1 and ev["categories"] == ["Head Office", "Plant", "Sales"]
    with session_scope(engine) as s:
        plant = live.people_events(s, today, 90, "Plant")
    assert plant["window_days"] == 90 and plant["from"] == "2026-09-05"
    assert (plant["summary"]["headcount"], plant["summary"]["joiners"], plant["summary"]["notice"]) == (1, 0, 1) and not plant["leavers"]
    with app_client(settings, engine) as c:
        assert c.get("/api/v1/command-centre/people-events", params={"days": 5}).status_code == 422
        r = c.get("/api/v1/command-centre/people-events", params={"days": 365, "category": "Sales"}).json()
        assert r["window_days"] == 365 and r["summary"]["headcount"] == 1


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


EVERYONE_EXPECTED = 3                                                # SL00002 has resigned: not active


def test_pocket_sales_people_join_the_live_view_and_history(settings, engine, monkeypatch):
    """HR names the few Sales people who sit in the Head Office and punch in Pocket HRMS (the rest of Sales is Bizom); they
    count as Head Office (category and main location) in the live view, history and people, and not in Field Sales; any earlier day can be opened, and history covers a range with the period before."""
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    day = date(2026, 11, 13)
    with session_scope(engine) as s:
        sync_employees(s, "t", client=pocket(EMPLOYEES))
        sync_attendance(s, day, day, "t", client=pocket(EMPLOYEES, PUNCHES))
    with app_client(settings, engine) as c:
        assert c.get("/api/v1/command-centre/settings").json()["pocket_sales_codes"] == []
        bad = c.put("/api/v1/command-centre/settings", json={"pocket_sales_codes": ["NOPE1"]}, headers=H)
        assert bad.status_code == 422 and "NOPE1" in bad.json()["detail"]
        saved = c.put("/api/v1/command-centre/settings", json={"pocket_sales_codes": [" sl00001 ", "SL00001"]}, headers=H).json()
        assert saved["pocket_sales_codes"] == ["SL00001"] and saved["people"][0]["name"] == "Asha Field"

        live = c.get("/api/v1/command-centre/live", params={"date": "2026-11-13"}).json()
        assert live["date"] == "2026-11-13" and live["expected"] == 3 and live["pocket_sales"] == 1 and live["counts"]["not_in"] == 1
        only = c.get("/api/v1/command-centre/live", params={"date": "2026-11-13", "category": "pocket_sales"}).json()
        assert only["expected"] == 1 and only["counts"]["not_in"] == 1
        who = c.get("/api/v1/command-centre/live/people", params={"date": "2026-11-13", "state": "not_in"}).json()
        assert [r["code"] for r in who["rows"]] == ["SL00001"] and who["rows"][0]["status"] == "Absent"   # a finished day
        assert c.get("/api/v1/command-centre/live", params={"date": "2999-01-01"}).status_code == 422

        h = c.get("/api/v1/command-centre/history", params={"from": "2026-11-10", "to": "2026-11-16"}).json()
        assert [d["date"] for d in h["days"]] == ["2026-11-13"]                 # days without Pocket data are skipped, not absent
        assert h["summary"]["present_pct"] == 66.7 and h["summary"]["absent_days"] == 1 and h["summary"]["days"] == 1
        assert h["absent_people"][0]["code"] == "SL00001" and h["previous"]["days"] == 0
        # they sit in the Head Office: counted under its main location, not their own Pocket HRMS location ("Delhi")
        assert h["heatmap"]["groups"] == ["HO Delhi", "Rudrapur"] and h["heatmap"]["dates"] == ["2026-11-13"]
        assert h["heatmap"]["people"] == [2, 1] and h["heatmap"]["averages"] == [50.0, 100.0]
        assert who["rows"][0]["location"] == "HO Delhi"
        cats = c.get("/api/v1/command-centre/live", params={"date": "2026-11-13", "group": "category"}).json()["groups"]
        assert {g["name"]: g["expected"] for g in cats} == {"Head Office": 2, "Plant": 1}
        assert c.get("/api/v1/command-centre/live", params={"date": "2026-11-13", "category": "Head Office"}).json()["expected"] == 2
        assert c.get("/api/v1/command-centre/live", params={"date": "2026-11-13", "category": "Sales"}).json()["expected"] == 0
        sales = c.get("/api/v1/command-centre").json()["sales"]                 # Field Sales = Bizom people only
        assert sales["sales_workforce_pocket"] == 0 and sales["sales_at_head_office"] == 1
        ev = c.get("/api/v1/command-centre/people-events", params={"category": "Head Office"}).json()
        assert ev["summary"]["headcount"] == 2 and "Sales" in ev["categories"]
        assert c.get("/api/v1/command-centre/people-events", params={"category": "Sales"}).json()["summary"]["headcount"] == 0
        late = c.get("/api/v1/command-centre/history", params={"from": "2026-11-13", "to": "2026-11-13", "category": "all"}).json()
        assert late["days"][0]["expected"] == EVERYONE_EXPECTED
        assert c.get("/api/v1/command-centre/history", params={"from": "2026-08-01", "to": "2026-11-16"}).status_code == 422
        assert c.get("/api/v1/command-centre/history", params={"from": "2026-11-16", "to": "2026-11-10"}).status_code == 422


def test_spelling_variants_fold_together_and_duplicates_are_flagged(settings, engine, monkeypatch):
    """One location spelt two ways is one group (live, history, workforce, drill-down); possible duplicate people,
    test / candidate records and two-way spellings show as data checks with the records behind them."""
    from command_centre import live
    from database.models.staff import PocketEmployee
    from sqlalchemy import select

    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    day = date(2026, 11, 13)
    extra = [{"Code": "E6", "FName": "Second Office", "Department": "IT", "Category": "Head Office", "Location": "HO DELHI",
              "HOD": "AMIT ANAND", "EmpStatus": "Live"},
             {"Code": "CAND-0001", "FName": "Present OnTime", "Department": "IT", "Category": "Head Office", "Location": "HO Delhi",
              "HOD": "Amit Anand", "EmpStatus": "Live"},
             {"Code": "SL00009", "FName": "Typo Town", "Department": "Sales", "Category": "Sales", "Location": "RUDRAPURR",
              "HOD": "Hod One", "EmpStatus": "Live"}]
    with session_scope(engine) as s:
        sync_employees(s, "t", client=pocket(EMPLOYEES + extra))
        sync_attendance(s, day, day, "t", client=pocket(EMPLOYEES + extra, PUNCHES))
    with session_scope(engine) as s:
        e = {x.code: x for x in s.scalars(select(PocketEmployee))}
        e["E1"].date_of_joining = e["CAND-0001"].date_of_joining = date(2026, 11, 1)        # same name, same joining date
    with session_scope(engine) as s:
        body = live.live_today(s, day, "11:00")
        assert {g["name"]: g["expected"] for g in body["groups"]} == {"HO Delhi": 3, "Rudrapur": 1}
        assert live.live_people(s, day, "11:00", group="location", name="HO DELHI")["total"] == 3
        h = live.history(s, day, day, day + timedelta(days=1), "11:00", live.Scope())
        assert h["heatmap"]["groups"][0] in ("HO Delhi", "Rudrapur") and "HO DELHI" not in h["heatmap"]["groups"]
    with app_client(settings, engine) as c:
        body = c.get("/api/v1/command-centre").json()
        locs = {r["name"]: r["count"] for r in body["workforce"]["by_location"]}
        assert locs["HO Delhi"] == 3 and "HO DELHI" not in locs
        hods = {r["name"]: r["count"] for r in body["workforce"]["by_hod"]}
        assert hods["Amit Anand"] == 3 and "AMIT ANAND" not in hods
        assert c.get("/api/v1/command-centre/workforce", params={"location": "HO DELHI"}).json()["total"] == 3
        keys = {i["key"]: i for i in body["attention"]}
        assert keys["conflict_same_person"]["count"] == 2 and keys["conflict_same_person"]["severity"] == "fail"
        assert keys["conflict_placeholder"]["count"] == 1 and keys["conflict_spelling"]["count"] == 2   # location and HOD
        same = c.get("/api/v1/command-centre/conflicts", params={"kind": "SAME_PERSON"}).json()["rows"]
        assert sorted(r["code"] for r in same) == ["CAND-0001", "E1"] and "deactivate the extra record" in same[0]["detail"]
        spelling = c.get("/api/v1/command-centre/conflicts", params={"kind": "SPELLING"}).json()["rows"]
        assert any("HO Delhi (2)" in r["detail"] and "HO DELHI (1)" in r["detail"] for r in spelling)
        alike = c.get("/api/v1/command-centre/conflicts", params={"kind": "LOOK_ALIKE"}).json()["rows"]
        assert len(alike) == 1 and "Rudrapur (1) and RUDRAPURR (1)" in alike[0]["detail"]


def test_sales_at_head_office_never_count_in_field_sales_from_bizom(settings, staffed, monkeypatch):
    """A Sales person who sits at the Head Office (Pocket HRMS) and still appears in a Bizom export is counted once: with
    Head Office. Field Sales day figures and history leave their Bizom row out; the stored upload is not changed."""
    engine = staffed
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    with session_scope(engine) as s:
        sync_employees(s, "t", client=pocket(EMPLOYEES))
        m2.process(s, [("att.csv", attendance_csv())], "tester")
    with app_client(settings, engine) as c:
        before = c.get("/api/v1/command-centre").json()["sales"]["latest"]
        c.put("/api/v1/command-centre/settings", json={"pocket_sales_codes": ["SL00001"]}, headers=H)
        body = c.get("/api/v1/command-centre").json()["sales"]
        after = body["latest"]
        assert body["head_office_in_bizom"] == 1
        assert after["people"] == before["people"] - 1 and after["present"] == before["present"] - 1      # SL00001 was present
        assert after["attendance_pct"] is not None and after["attendance_pct"] < before["attendance_pct"]
        day = after["date"]
        hist = c.get("/api/v1/command-centre/module-history", params={"module": "sales", "from": day, "to": day}).json()
        assert hist["days"][0]["employees"] == after["people"] and hist["days"][0]["attendance_pct"] == after["attendance_pct"]
    with session_scope(engine) as s:
        from database.models.sales import SalesDayUpload
        from sqlalchemy import select
        assert s.scalar(select(SalesDayUpload.people)) == before["people"]                                  # nothing rewritten


def test_hero_columns_and_location_aliases(settings, engine, monkeypatch):
    """The hero has one column per category: the live view always carries Head Office and Plant (Sales people at the Head
    Office counted there) whatever the grouping; a verified misspelt location groups with its correct spelling."""
    from command_centre import live

    assert live.canon("Sahaanpur") == live.canon("SAHARANPUR") == "SAHARANPUR"
    assert live.canon("Saharanpur ") == "SAHARANPUR" and live.canon("Rudrapur") == "RUDRAPUR"
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    rows = EMPLOYEES + [{"Code": "E7", "FName": "Typo Town", "Department": "Production", "Category": "Plant", "Location": "SAHAANPUR",
                         "HOD": "Sunil Kumar", "EmpStatus": "Live"},
                        {"Code": "E8", "FName": "Right Town", "Department": "Production", "Category": "Plant", "Location": "SAHARANPUR",
                         "HOD": "Sunil Kumar", "EmpStatus": "Live"},
                        {"Code": "E9", "FName": "Right Again", "Department": "Production", "Category": "Plant", "Location": "SAHARANPUR",
                         "HOD": "Sunil Kumar", "EmpStatus": "Live"}]
    day = date(2026, 11, 13)
    with session_scope(engine) as s:
        sync_employees(s, "t", client=pocket(rows))
        sync_attendance(s, day, day, "t", client=pocket(rows, PUNCHES))
    with app_client(settings, engine) as c:
        c.put("/api/v1/command-centre/settings", json={"pocket_sales_codes": ["SL00001"]}, headers=H)
        for group in ("location", "department"):
            body = c.get("/api/v1/command-centre/live", params={"date": "2026-11-13", "group": group}).json()
            assert {g["name"]: g["expected"] for g in body["by_category"]} == {"Head Office": 2, "Plant": 4}
        locs = {g["name"]: g["expected"] for g in c.get("/api/v1/command-centre/live", params={"date": "2026-11-13"}).json()["groups"]}
        assert locs.get("SAHARANPUR") == 3 and "SAHAANPUR" not in locs
        kinds = {r["kind"] for r in c.get("/api/v1/command-centre/conflicts", params={"kind": "SPELLING"}).json()["rows"]}
        assert kinds == {"SPELLING"}
