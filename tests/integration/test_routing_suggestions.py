"""Routing from the API: suggestions worked out from Pocket HRMS; HR applies them; nothing changes on its own."""

from __future__ import annotations

from fastapi.testclient import TestClient

from api.main import CSRF_HEADER, create_app
from database.connection import session_scope
from database.models.daily import Employee, EmployeeChange
from database.models.sales import SalesEmployee
from database.models.staff import PocketEmployee, PocketReportingLine
from tests.conftest import TEST_PASSWORD
from workforce.routing_suggest import apply, suggestions

H = {CSRF_HEADER: "1"}


def p(code, name, category="Head Office", email=None, hod="Asha Hod"):
    return PocketEmployee(code=code, name=name, category=category, department="IT", hod_name=hod, emp_status="Live",
                          is_active=True, work_email=email, raw_hash="x")


def seed(engine):
    with session_scope(engine) as s:
        s.add_all([p("HO1", "Ravi One"), p("HO2", "Sita Two"), p("HO3", "New Person"),
                   p("MGR", "Manoj Manager", email="Manoj.M@apis.example"), p("HODP", "Asha Hod", email="asha@apis.example"),
                   p("SL1", "Sales One", "Sales")])
        s.add_all([PocketReportingLine(employee_code=c, manager_code="MGR", manager_name="Manoj Manager")
                   for c in ("HO1", "HO2", "HO3", "SL1")])
        s.add(Employee(code="HO1", name="Ravi One", status="ACTIVE", hod_name="Asha Hod"))                  # gaps to fill
        s.add(Employee(code="HO2", name="Sita Two", status="ACTIVE", hod_name="Asha Hod", hod_email="asha@apis.example",
                       reporting_manager="Someone Else", team_lead_email="lead@apis.example"))             # HR's own values
        s.add(Employee(code="MGR", name="Manoj Manager", status="ACTIVE"))
        s.add(Employee(code="HODP", name="Asha Hod", status="ACTIVE"))
        s.add(SalesEmployee(code="SL1", name="Sales One", status="ACTIVE"))


def test_suggestions_fill_gaps_flag_differences_and_list_missing_people(engine):
    seed(engine)
    with session_scope(engine) as s:
        out = suggestions(s)
        before = {e.code: (e.reporting_manager, e.team_lead_email, e.hod_email) for e in s.query(Employee)}
    by = {i["id"]: i for i in out["items"]}
    assert by["HO:HO1:reporting_manager"]["suggested"] == "Manoj Manager" and by["HO:HO1:reporting_manager"]["kind"] == "fill"
    assert by["HO:HO1:team_lead_email"]["suggested"] == "manoj.m@apis.example"
    assert by["HO:HO1:hod_email"]["suggested"] == "asha@apis.example"                 # exactly one person called Asha Hod
    assert by["HO:HO2:reporting_manager"]["kind"] == "differs" and by["HO:HO2:reporting_manager"]["current"] == "Someone Else"
    assert "HO:HO2:hod_email" not in by                                                 # already filled
    assert by["HO:HO3:new"]["kind"] == "new" and by["HO:HO3:new"]["suggested"]["team_lead_email"] == "manoj.m@apis.example"
    assert by["SALES:SL1:manager_email"]["suggested"] == "manoj.m@apis.example"
    with session_scope(engine) as s:                                                    # listing changed nothing
        assert {e.code: (e.reporting_manager, e.team_lead_email, e.hod_email) for e in s.query(Employee)} == before


def test_apply_only_what_hr_picked_through_the_masters_with_history(engine):
    seed(engine)
    with session_scope(engine) as s:
        res = apply(s, ["HO:HO1:team_lead_email", "HO:HO3:new", "SALES:SL1:manager_email", "HO:NOPE:x"], "hr.one")
    assert sorted(res["applied"]) == ["HO:HO1:team_lead_email", "HO:HO3:new", "SALES:SL1:manager_email"]
    assert res["not_found"] == ["HO:NOPE:x"] and res["failed"] == []
    with session_scope(engine) as s:
        e1 = s.query(Employee).filter_by(code="HO1").one()
        assert e1.team_lead_email == "manoj.m@apis.example" and e1.reporting_manager is None     # only the picked field
        assert s.query(Employee).filter_by(code="HO2").one().reporting_manager == "Someone Else"  # HR's value kept
        assert s.query(Employee).filter_by(code="HO3").one().team_lead_email == "manoj.m@apis.example"
        assert s.query(SalesEmployee).filter_by(code="SL1").one().manager_email == "manoj.m@apis.example"
        assert {c.employee_code for c in s.query(EmployeeChange)} >= {"HO1", "HO3"}


def test_routes_and_permissions(settings, engine, tmp_path, make_user):
    seed(engine)
    make_user("hr.one", ["HR"])
    make_user("viewer", ["VIEWER"])
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "local"})})
    with TestClient(create_app(local, engine, frontend_dist=tmp_path / "no-dist")) as c:
        c.post("/api/v1/auth/login", json={"username": "viewer", "password": TEST_PASSWORD}, headers=H)
        assert c.get("/api/v1/routing/suggestions").json()["counts"]["new"] == 1
        assert c.post("/api/v1/routing/suggestions/apply", json={"ids": ["HO:HO3:new"]}, headers=H).status_code == 403
        c.post("/api/v1/auth/logout", headers=H)
        c.post("/api/v1/auth/login", json={"username": "hr.one", "password": TEST_PASSWORD}, headers=H)
        r = c.post("/api/v1/routing/suggestions/apply", json={"ids": ["HO:HO3:new"]}, headers=H)
        assert r.status_code == 200 and r.json()["applied"] == ["HO:HO3:new"]
        assert c.post("/api/v1/routing/suggestions/apply", json={"ids": []}, headers=H).status_code == 422
