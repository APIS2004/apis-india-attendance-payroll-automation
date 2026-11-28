"""Module 3 data platform (phase P2): change history, missing / returned employees, partial-response guard, duplicate codes,
scheduled sync with a cross-process lock, the central workforce service and the monitor check. Synthetic data only."""

from __future__ import annotations

import json
import threading
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from api.main import CSRF_HEADER, create_app
from database.connection import session_scope
from database.models.daily import Employee as RoutingEmployee
from database.models.sales import SalesEmployee
from database.models.staff import PocketAttendance, PocketChange, PocketEmployee, PocketSyncRun
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.client import PocketHRMSClient
from integrations.pockethrms import sync as sync_mod
from integrations.pockethrms.sync import sync_attendance, sync_employees
from monitoring.health import Status
import workforce

H = {CSRF_HEADER: "1"}


def emp(code, name="Person", dept="IT", status="Live", category="Head Office", **extra):
    return {"Code": code, "FName": name, "Department": dept, "Designation": "Engineer", "Category": category,
            "Location": "HO Delhi", "HOD": "Amit Anand", "EmpStatus": status, "DateOfJoining": "2024-01-10T00:00:00", **extra}


def att(code, day="26/11/2026", in_t="09:30", out_t="18:30"):
    return {"EmployeeCode": code, "EmployeeName": "X", "Date": day, "InTime": in_t, "OutTime": out_t, "EarlyTime": "-",
            "LateTime": "-", "TotalWorkingHrs": "09:00", "OTHours": "-", "NormalWorkingHours": "09:00",
            "NormalWorkingHoursWOHO": "-"}


def client(emp_rows=None, att_rows=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if "GetEmployeeMasterfiltered" in str(request.url):
            return httpx.Response(200, json=emp_rows or [])
        return httpx.Response(200, json=att_rows or [])

    return PocketHRMSClient(auth=AuthenticationManager(token="unit-test-token"), transport=httpx.MockTransport(handler),
                            backoff_seconds=0.0)


def changes(s, entity="EMPLOYEE"):
    return [(c.employee_code, c.action, json.loads(c.changes) if c.changes else None)
            for c in s.scalars(select(PocketChange).where(PocketChange.entity == entity).order_by(PocketChange.id))]


def test_employee_history_unchanged_rows_untouched_and_missing_returned(engine):
    with session_scope(engine) as s:
        sync_employees(s, "t", client=client([emp("E001", dept="IT"), emp("E002")]))
    with session_scope(engine) as s:
        before = s.scalar(select(PocketEmployee.synced_at).where(PocketEmployee.code == "E002"))
        sync_employees(s, "t", client=client([emp("E001", dept="Finance"), emp("E002")]))
    with session_scope(engine) as s:
        assert s.scalar(select(PocketEmployee.synced_at).where(PocketEmployee.code == "E002")) == before   # not rewritten
        hist = changes(s)
        assert ("E001", "NEW", None) in hist and ("E002", "NEW", None) in hist
        assert ("E001", "UPDATED", {"department": ["IT", "Finance"]}) in hist
        assert not any(c == "E002" and a == "UPDATED" for c, a, _ in hist)
        sync_employees(s, "t", client=client([emp("E001", dept="Finance")]))           # E002 no longer returned
    with session_scope(engine) as s:
        e2 = s.scalar(select(PocketEmployee).where(PocketEmployee.code == "E002"))
        assert e2 is not None and e2.missing_since is not None                          # marked, never deleted
        assert ("E002", "MISSING", None) in changes(s)
        assert workforce.person(s, "e002").is_active is False
        sync_employees(s, "t", client=client([emp("E001", dept="Finance"), emp("E002")]))
    with session_scope(engine) as s:
        assert s.scalar(select(PocketEmployee.missing_since).where(PocketEmployee.code == "E002")) is None
        assert any(c == "E002" and a == "RETURNED" for c, a, _ in changes(s))


def test_partial_response_marks_nobody_missing(engine):
    full = [emp(f"E{i:03d}") for i in range(30)]
    with session_scope(engine) as s:
        sync_employees(s, "t", client=client(full))
        out = sync_employees(s, "t", client=client(full[:5]))
        assert out.status == "SUCCESS"
        run = s.get(PocketSyncRun, out.run_id)
        assert "partial" in json.loads(run.details)["warning"]
        assert s.scalar(select(func.count()).select_from(PocketEmployee).where(PocketEmployee.missing_since.is_not(None))) == 0


def test_duplicate_codes_are_listed_for_hr(engine):
    with session_scope(engine) as s:
        out = sync_employees(s, "t", client=client([emp("SL00157", name="A"), emp("sl00157", name="B", status="Resignation"), emp("E1")]))
        assert json.loads(s.get(PocketSyncRun, out.run_id).details)["duplicate_codes"] == ["SL00157"]
        kinds = {(c.code, c.kind) for c in workforce.conflicts(s)}
        assert ("SL00157", "DUPLICATE_CODE") in kinds


def test_attendance_changes_are_kept_and_unchanged_rows_untouched(engine):
    d = date(2026, 11, 26)
    with session_scope(engine) as s:
        sync_employees(s, "t", client=client([emp("E001"), emp("E002")]))
        sync_attendance(s, d, d, "t", client=client(att_rows=[att("E001"), att("E002")]))
    with session_scope(engine) as s:
        stamp = s.scalar(select(PocketAttendance.synced_at).where(PocketAttendance.employee_code == "E002"))
        sync_attendance(s, d, d, "t", client=client(att_rows=[att("E001", out_t="20:00"), att("E002")]))
    with session_scope(engine) as s:
        assert s.scalar(select(PocketAttendance.synced_at).where(PocketAttendance.employee_code == "E002")) == stamp
        hist = [(c.employee_code, c.day, json.loads(c.changes)) for c in s.scalars(select(PocketChange).where(PocketChange.entity == "ATTENDANCE"))]
        assert len(hist) == 1 and hist[0][0] == "E001" and hist[0][1] == d and hist[0][2]["out_time"] == ["18:30", "20:00"]


def test_old_run_log_rows_are_pruned(engine):
    with session_scope(engine) as s:
        s.add(PocketSyncRun(sync_type="EMPLOYEES", status="SUCCESS", triggered_by="old",
                            started_at=datetime.now(timezone.utc) - timedelta(days=40)))
        s.flush()
        sync_employees(s, "t", client=client([emp("E001")]))
        assert s.scalar(select(func.count()).select_from(PocketSyncRun).where(PocketSyncRun.triggered_by == "old")) == 0


# ---------------------------------------------------------------- scheduling (D4)
@pytest.fixture
def fake_api(monkeypatch):
    calls = []

    def fake_emp(session, actor, **kw):
        calls.append("employees")
        return sync_employees(session, actor, client=client([emp("E001")]))

    def fake_att(session, from_date, to_date, actor, **kw):
        calls.append("attendance")
        return sync_attendance(session, from_date, to_date, actor, client=client(att_rows=[]))

    import integrations.pockethrms.autosync as auto
    monkeypatch.setattr(auto, "sync_employees", fake_emp)
    monkeypatch.setattr(auto, "sync_attendance", fake_att)
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    return calls


def ist(hour):
    return datetime(2026, 11, 28, hour, 5, tzinfo=timezone(timedelta(hours=5, minutes=30)))


def test_schedule_runs_master_hourly_and_attendance_by_day(settings, engine, fake_api):
    from integrations.pockethrms.autosync import run_scheduled

    from core.timeutils import now_utc

    r1 = run_scheduled(settings, engine, now=ist(9))
    assert r1["employees"] == "SUCCESS" and r1["attendance"] == "SUCCESS"          # 09:05 IST: both run
    t0 = now_utc()                                                                  # when that master sync finished
    assert run_scheduled(settings, engine, now=t0 + timedelta(minutes=15))["employees"].startswith("skipped")
    assert run_scheduled(settings, engine, now=t0 + timedelta(minutes=70))["employees"] == "SUCCESS"   # hourly
    assert fake_api.count("employees") == 2
    late = run_scheduled(settings, engine, now=ist(23))                             # 23:05 IST: no attendance
    assert late["attendance"].startswith("skipped")


def test_schedule_is_locked_across_processes_and_needs_a_token(settings, engine, fake_api, monkeypatch):
    from daily.jobs import JobLocked, job_lock
    from integrations.pockethrms.autosync import LOCK_NAME, run_scheduled

    with job_lock(settings, LOCK_NAME):
        with pytest.raises(JobLocked):
            run_scheduled(settings, engine)
    monkeypatch.delenv("POCKET_HRMS_AUTH_TOKEN")
    assert run_scheduled(settings, engine)["employees"] == "not_configured"


def test_web_app_no_longer_starts_a_sync_thread(settings, engine, tmp_path, monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)       # the old code only skipped the thread under pytest
    create_app(settings, engine, frontend_dist=tmp_path / "none")
    assert not [t for t in threading.enumerate() if "pocket" in t.name.lower()]


def test_sync_now_shares_the_lock(settings, engine, make_user, monkeypatch):
    from daily.jobs import job_lock
    from integrations.pockethrms.autosync import LOCK_NAME

    monkeypatch.setattr(sync_mod, "PocketHRMSClient", lambda: client([emp("E001")]))
    import api.routers.staff as staff_router
    monkeypatch.setattr(staff_router, "sync_employees", lambda db, actor: sync_employees(db, actor, client=client([emp("E001")])))
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "none"})})
    with TestClient(create_app(local, engine), base_url="http://localhost") as c:
        with job_lock(settings, LOCK_NAME):
            assert c.post("/api/v1/staff/sync/employees", headers=H).status_code == 409
        assert c.post("/api/v1/staff/sync/employees", headers=H).status_code == 200


# ---------------------------------------------------------------- workforce service (D1)
def test_workforce_identity_routing_classification_and_conflicts(engine):
    with session_scope(engine) as s:
        sync_employees(s, "t", client=client([emp("E001", name="Asha Verma", dept="IT"), emp("E002", name="Bimal Roy", category="Plant"),
                                              emp("S001", name="Ravi", category="Sales"), emp("E003", status="Resignation")]))
        s.add(RoutingEmployee(code="E001", name="Asha  verma", department="Finance", hod_email="hod@example.com",
                              team_lead_email="lead@example.com", status="ACTIVE"))
        s.add(RoutingEmployee(code="E003", name="Person", status="ACTIVE"))            # left in Pocket HRMS, active locally
        s.add(RoutingEmployee(code="X999", name="Only Local", status="ACTIVE"))
        s.add(SalesEmployee(code="S001", name="Ravi Kumar", manager_email="mgr@example.com", status="ACTIVE"))
    with session_scope(engine) as s:
        p = workforce.person(s, " e001 ")
        assert p.source == workforce.service.POCKET and p.department == "IT"        # Pocket HRMS wins for identity
        assert workforce.person(s, "X999").source == workforce.service.M1_ROUTING    # local only: clearly labelled
        r = workforce.routing(s, "E001")
        assert r.m1["team_lead_email"] == "lead@example.com" and r.m2 is None
        assert workforce.routing(s, "S001").m2["manager_email"] == "mgr@example.com"
        assert workforce.classification(s) == {"Head Office": 1, "Plant": 1, "Sales": 1}
        assert {p.code for p in workforce.people(s, category="sales")} == {"S001"}
        assert "X999" in {p.code for p in workforce.people(s, include_local_only=True)}
        kinds = {(c.code, c.kind) for c in workforce.conflicts(s)}
        assert ("E001", "DEPARTMENT") in kinds and ("E001", "NAME") not in kinds       # spacing / case is not a conflict
        assert ("E003", "STATUS") in kinds and ("X999", "NOT_IN_POCKET") in kinds and ("S001", "NAME") in kinds


def test_workforce_is_read_only(engine):
    with session_scope(engine) as s:
        sync_employees(s, "t", client=client([emp("E001")]))
    with session_scope(engine) as s:
        n = s.scalar(select(func.count()).select_from(PocketChange))
        workforce.people(s, include_local_only=True); workforce.conflicts(s); workforce.classification(s)
        workforce.punches(s, "E001", date(2026, 11, 1), date(2026, 11, 30))
        assert not s.new and not s.dirty and s.scalar(select(func.count()).select_from(PocketChange)) == n


# ---------------------------------------------------------------- monitor
def test_monitor_pocket_hrms_check(engine, monkeypatch):
    from monitoring.ops import check_pocket_hrms

    monkeypatch.delenv("POCKET_HRMS_AUTH_TOKEN", raising=False)
    assert check_pocket_hrms(engine).status is Status.OK                    # not set up yet
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    assert check_pocket_hrms(engine).status is Status.FAIL                  # token set, never synced
    with session_scope(engine) as s:
        sync_employees(s, "t", client=client([emp("E001")]))
        sync_attendance(s, date(2026, 11, 26), date(2026, 11, 26), "t", client=client(att_rows=[]))
    assert check_pocket_hrms(engine).status is Status.OK
    with session_scope(engine) as s:
        s.add(PocketSyncRun(sync_type="ATTENDANCE", status="FAILED", error_kind="AUTH_FAILED", triggered_by="t"))
    r = check_pocket_hrms(engine)
    assert r.status is Status.FAIL and "token rejected" in r.detail
