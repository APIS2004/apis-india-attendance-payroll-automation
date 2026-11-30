"""API mode page: live coverage of every attendance input (what Pocket HRMS delivers, what is still manual)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from fastapi.testclient import TestClient

from api.main import create_app
from database.connection import session_scope
from database.models.daily import Employee
from database.models.sales import SalesDayUpload, SalesEmployee
from database.models.staff import PocketDayStatus, PocketEmployee, PocketReportingLine, PocketSyncRun
from workforce.coverage import coverage

TODAY = date(2026, 11, 30)
NOW = datetime(2026, 11, 30, 6, 0, tzinfo=timezone.utc)


def emp(code, category="Head Office", email=None, active=True):
    return PocketEmployee(code=code, name=f"Person {code}", category=category, department="IT", designation="Exec",
                          location="Delhi", hod_name="Hod", emp_status="Live" if active else "Resignation", is_active=active,
                          work_email=email, raw_hash="x")


def run(kind, status="SUCCESS", ago=timedelta(minutes=20)):
    return PocketSyncRun(sync_type=kind, status=status, triggered_by="test", started_at=NOW - ago, finished_at=NOW - ago)


def seed(engine, *, day_status_codes=("HO1", "HO2", "PL1", "PL2"), sync_ok=True):
    with session_scope(engine) as s:
        s.add_all([emp("HO1", email="ho1@apis.example"), emp("HO2"), emp("PL1", "Plant"), emp("PL2", "Plant"),
                   emp("MGR", "AONE", email="mgr@apis.example"), emp("SL1", "Sales"), emp("OLD", active=False)])
        s.add_all([PocketDayStatus(employee_code=c, attendance_date=TODAY - timedelta(days=1), status="Present")
                   for c in day_status_codes])
        s.add_all([run("EMPLOYEES"), run("DAY_STATUS", "SUCCESS" if sync_ok else "FAILED"), run("REPORTING_LINES"),
                   run("HOLIDAYS"), run("ATTENDANCE")])
        s.add_all([PocketReportingLine(employee_code="HO2", manager_code="MGR", manager_name="Manager"),
                   PocketReportingLine(employee_code="PL1", manager_code="HO1", manager_name="Ho One")])
        s.add(Employee(code="HO1", name="Ho One", hod_email="hod@apis.example", status="ACTIVE"))
        s.add(SalesEmployee(code="SL1", name="Sales One", manager_email="asm@apis.example", status="ACTIVE"))
        s.add(SalesDayUpload(report_date=TODAY - timedelta(days=1), attendance_file="20447.xlsx", eod_file=None,
                             calls_file="6472.xlsx", people=1, summary="{}", uploaded_by="hr"))


def test_rows_say_what_the_api_delivers_and_what_is_manual(engine):
    seed(engine)
    with session_scope(engine) as s:
        out = coverage(s, today=TODAY, now=NOW)
    by = {r["key"]: r for r in out["rows"]}
    assert (by["ho_day_status"]["status"], by["ho_day_status"]["have"], by["ho_day_status"]["of"]) == ("API", 4, 4)
    assert by["ho_day_status"]["replaces"] == "Attendance Summary upload"
    assert by["ho_permissions"]["status"] == "MANUAL" and "not in any Pocket HRMS API" in by["ho_permissions"]["source"]
    assert by["hod_email"]["status"] == "MANUAL" and (by["hod_email"]["have"], by["hod_email"]["of"]) == (1, 1)
    assert by["bizom"]["status"] == "MANUAL" and "2 of 3 reports" in by["bizom"]["note"]
    # reporting manager: 2 of 6 active people; manager email can be worked out for both (MGR and HO1 have work emails)
    assert (by["reporting_manager"]["have"], by["reporting_manager"]["of"], by["reporting_manager"]["status"]) == (2, 6, "PARTIAL")
    assert by["manager_email"]["have"] == 2
    assert by["people"]["status"] == "API" and "work email" in by["people"]["note"]
    assert out["summary"]["MANUAL"] >= 3
    r = out["readiness"]
    assert r["ready"] is False and r["mode"] == "off" and any("parallel" in b for b in r["blockers"])


def test_a_failed_or_thin_sync_is_partial_not_api(engine):
    seed(engine, day_status_codes=("HO1",), sync_ok=False)
    with session_scope(engine) as s:
        by = {r["key"]: r for r in coverage(s, today=TODAY, now=NOW)["rows"]}
    assert by["ho_day_status"]["status"] == "PARTIAL" and by["ho_day_status"]["pct"] == 25.0
    assert by["ho_day_status"]["last_sync"]["status"] == "FAILED"


def test_coverage_endpoint(settings, engine, tmp_path):
    seed(engine)
    with TestClient(create_app(settings, engine, frontend_dist=tmp_path / "no-dist")) as c:   # no-login: local admin
        body = c.get("/api/v1/api-mode/coverage").json()
    assert {r["key"] for r in body["rows"]} >= {"ho_day_status", "ho_permissions", "bizom", "manager_email", "holidays"}
    assert set(body["summary"]) == {"API", "PARTIAL", "MANUAL", "MISSING"} and "readiness" in body
