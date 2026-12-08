"""Head Office routing master from Pocket HRMS: employees come from the API and are mapped automatically; HR edits
only what the API leaves empty. Off until HR switches it on."""

from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient

from api.main import CSRF_HEADER, create_app
from database.connection import session_scope
from database.models.daily import Employee, EmployeeChange
from database.models.staff import PocketEmployee, PocketReportingLine
from tests.conftest import TEST_PASSWORD
from workforce import ho_automap

H = {CSRF_HEADER: "1"}


def p(code, name, category="Head Office", hod="Asha Hod", dept="IT", active=True, **kw):
    return PocketEmployee(code=code, name=name, category=category, department=dept, hod_name=hod, emp_status="Live",
                          is_active=active, raw_hash="x", date_of_joining=date(2024, 1, 10), **kw)


def seed(engine):
    with session_scope(engine) as s:
        s.add_all([p("HO1", "Ravi One"), p("HO2", "Sita Two", dept="Finance", hod="NA"), p("HO3", "New Person"),
                   p("HO4", "Gone Person", active=False, last_working_date=date(2026, 12, 1)), p("HO5", "Back Again"),
                   p("SL1", "Sales One", "Sales")])
        s.add(PocketReportingLine(employee_code="HO1", manager_code="HO2", manager_name="Sita Two"))
        # HR's master: HO1 has an old department and HR's routing emails; HO2's HOD is HR's (Pocket HRMS says NA)
        s.add(Employee(code="HO1", name="Ravi One", department="Old Dept", status="ACTIVE", hod_name="Asha Hod",
                       hod_email="asha@apis.example", team_lead_email="lead@apis.example", date_of_joining=date(2024, 1, 10)))
        s.add(Employee(code="HO2", name="Sita Two", department="Finance", status="ACTIVE", hod_name="Vikram Hod",
                       hod_email="vikram@apis.example"))
        s.add(Employee(code="HO4", name="Gone Person", status="ACTIVE", department="IT", hod_name="Asha Hod", date_of_joining=date(2024, 1, 10)))
        s.add(Employee(code="HO5", name="Back Again", status="LEFT", exit_date=date(2026, 11, 1), department="IT",
                       hod_name="Asha Hod", date_of_joining=date(2024, 1, 10)))
        s.add(Employee(code="HRONLY", name="Added By HR", status="ACTIVE"))


def test_off_by_default_and_the_preview_changes_nothing(engine):
    seed(engine)
    with session_scope(engine) as s:
        assert not ho_automap.is_on(s) and ho_automap.run_if_on(s) == "off" and ho_automap.locked_fields(s) == {}
        pv = ho_automap.preview(s)
        assert pv["counts"] == {"add": 1, "update": 3, "left": 1, "restore": 1}
        assert {(u["code"], u["field"]) for u in pv["update"]} == {("HO1", "department"), ("HO1", "reporting_manager"),
                                                                   ("HO2", "date_of_joining")}
        assert pv["not_in_pocket"] == 1 and pv["add"][0]["code"] == "HO3"
        assert s.query(Employee).count() == 5 and s.query(EmployeeChange).count() == 0


def test_apply_adds_updates_api_fields_keeps_hr_routing_and_follows_status(engine):
    seed(engine)
    with session_scope(engine) as s:
        ho_automap.set_on(s, True, "hr.one")
        out = ho_automap.apply(s)
        assert out["status"] == "SUCCESS" and (out["added"], out["updated"], out["left"], out["restored"]) == (1, 2, 1, 1)
    with session_scope(engine) as s:
        e = {x.code: x for x in s.query(Employee)}
        assert e["HO1"].department == "IT" and e["HO1"].reporting_manager == "Sita Two"
        assert e["HO1"].hod_email == "asha@apis.example" and e["HO1"].team_lead_email == "lead@apis.example"   # HR's
        assert e["HO2"].hod_name == "Vikram Hod" and e["HO2"].hod_email == "vikram@apis.example"   # API empty: HR's kept
        assert e["HO3"].source == "POCKET" and e["HO3"].hod_email == "asha@apis.example"            # from HR's HOD list
        assert e["HO4"].status == "LEFT" and e["HO4"].exit_date == date(2026, 12, 1)
        assert e["HO5"].status == "ACTIVE" and "SL1" not in e and e["HRONLY"].status == "ACTIVE"
        assert {c.actor for c in s.query(EmployeeChange)} == {"Pocket HRMS"}
        locked = ho_automap.locked_fields(s)
        assert "hod_name" not in locked["HO2"] and "hod_name" in locked["HO1"] and "HRONLY" not in locked
        assert ho_automap.preview(s)["counts"] == {"add": 0, "update": 0, "left": 0, "restore": 0}   # idempotent
        assert ho_automap.get_config(s)["last_run"]["added"] == 1


def test_routing_master_edits_only_what_pocket_leaves_empty(settings, engine, tmp_path, make_user):
    seed(engine)
    make_user("hr.one", ["HR"])
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "local"})})
    with TestClient(create_app(local, engine, frontend_dist=tmp_path / "no-dist")) as c:
        c.post("/api/v1/auth/login", json={"username": "hr.one", "password": TEST_PASSWORD}, headers=H)
        assert c.get("/api/v1/routing/from-pocket").json()["counts"]["add"] == 1
        assert c.post("/api/v1/routing/from-pocket/run", headers=H).status_code == 409          # not switched on
        r = c.put("/api/v1/routing/from-pocket", json={"on": True}, headers=H)
        assert r.status_code == 200 and r.json()["result"]["added"] == 1 and r.json()["config"]["on"] is True
        lst = c.get("/api/v1/employees").json()
        by = {e["code"]: e for e in lst["employees"]}
        assert lst["from_pocket"] is True and "department" in by["HO1"]["from_api"] and by["HRONLY"]["from_api"] == []
        # a field Pocket HRMS fills: sent unchanged is fine, changed is refused
        same = c.put("/api/v1/employees/HO1", json={"department": "IT", "team_lead_email": "new.lead@apis.example"}, headers=H)
        assert same.status_code == 200 and same.json()["team_lead_email"] == "new.lead@apis.example"
        bad = c.put("/api/v1/employees/HO1", json={"department": "Sales"}, headers=H)
        assert bad.status_code == 422 and "Pocket HRMS" in bad.json()["detail"]
        # a field Pocket HRMS leaves empty: HR edits it
        assert c.put("/api/v1/employees/HO2", json={"hod_name": "Asha Hod", "hod_email": "asha@apis.example"},
                     headers=H).status_code == 200
        assert c.post("/api/v1/employees/HO1/left", json={"exit_date": "2026-12-05"}, headers=H).status_code == 409
        assert c.post("/api/v1/employees", json={"code": "HO3", "name": "X"}, headers=H).status_code == 409
        assert c.post("/api/v1/employees/import", files={"file": ("e.xlsx", b"x")}, headers=H).status_code == 409
        assert c.post("/api/v1/employees/HRONLY/left", json={"exit_date": "2026-12-05"}, headers=H).status_code == 200
        assert c.post("/api/v1/routing/from-pocket/run", headers=H).json()["status"] == "SUCCESS"


def test_employee_sync_maps_when_switched_on(settings, engine, monkeypatch):
    from integrations.pockethrms.autosync import run_scheduled
    from integrations.pockethrms.sync import sync_employees
    from tests.integration.test_workforce_platform import client, emp, ist
    import integrations.pockethrms.autosync as auto

    monkeypatch.setattr(auto, "sync_employees", lambda s, actor, **kw: sync_employees(s, actor, client=client([emp("E001")])))
    monkeypatch.setattr(auto, "sync_reporting_lines", lambda s, actor: type("R", (), {"status": "SUCCESS"})())
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    out = run_scheduled(settings, engine, now=ist(23), force_employees=True)
    assert out["employees"] == "SUCCESS" and out["routing_master"] == "off"
    with session_scope(engine) as s:
        assert s.query(Employee).count() == 0
        ho_automap.set_on(s, True, "hr.one")
    out = run_scheduled(settings, engine, now=ist(23), force_employees=True)
    assert out["routing_master"] == "SUCCESS"
    with session_scope(engine) as s:
        assert s.query(Employee).one().code == "E001"


def test_a_hod_renamed_by_pocket_keeps_the_email_unless_the_new_name_is_a_known_hod(engine):
    with session_scope(engine) as s:
        s.add_all([p("HO1", "Ravi One", hod="Asha"), p("HO2", "Sita Two", hod="Vikram Hod"), p("HO3", "Third", hod="Vikram Hod")])
        s.add(Employee(code="HO1", name="Ravi One", department="IT", status="ACTIVE", hod_name="Asha Hod",
                       hod_email="asha@apis.example", date_of_joining=date(2024, 1, 10)))
        s.add(Employee(code="HO2", name="Sita Two", department="IT", status="ACTIVE", hod_name="Asha Hod",
                       hod_email="asha@apis.example", date_of_joining=date(2024, 1, 10)))
        s.add(Employee(code="HO3", name="Third", department="IT", status="ACTIVE", hod_name="Vikram Hod",
                       hod_email="vikram@apis.example", date_of_joining=date(2024, 1, 10)))
    with session_scope(engine) as s:
        ho_automap.set_on(s, True, "hr.one")
        assert ho_automap.apply(s)["status"] == "SUCCESS"
    with session_scope(engine) as s:
        e = {x.code: x for x in s.query(Employee)}
        assert e["HO1"].hod_name == "Asha" and e["HO1"].hod_email == "asha@apis.example"          # spelling only: kept
        assert e["HO2"].hod_name == "Vikram Hod" and e["HO2"].hod_email == "vikram@apis.example"  # a known HOD: theirs
        assert e["HO3"].hod_email == "vikram@apis.example"                                         # unchanged
        assert ho_automap.apply(s)["updated"] == 0 and e["HO1"].hod_email == "asha@apis.example"   # stable on re-run
