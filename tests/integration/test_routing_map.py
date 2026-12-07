"""Routing master (GET /v1/routing/map): both modules, built live from the staff lists and settings.
Synthetic people, example.com addresses only."""

from __future__ import annotations

from fastapi.testclient import TestClient

from api.main import CSRF_HEADER, create_app
from database.connection import session_scope
from database.models.sales import SalesEmployee
from sales.config import SalesEmail, save_email
from daily.settings_store import get_email_settings, save_email_settings
from tests.integration.test_mail import routing_workbook

H = {CSRF_HEADER: "1"}


def _app(settings, engine, tmp_path):
    return TestClient(create_app(settings, engine, frontend_dist=tmp_path / "x"))


def test_head_office_map_follows_the_routing_rules(settings, engine, tmp_path):
    with session_scope(engine) as s:
        save_email_settings(s, get_email_settings(s, settings).model_copy(update={"director_report": False, "always_bcc": ["hr.head@example.com"]}), "t")
    with _app(settings, engine, tmp_path) as c:
        assert c.post("/api/v1/employees/import", headers=H, files={"file": ("routing.xlsx", routing_workbook())}).status_code == 200
        m = c.get("/api/v1/routing/map?module=HO").json()
    assert m["module"] == "HO" and m["glance"]["staff_active"] == 6 and m["glance"]["director_email"] == "off"
    rules = {r["key"]: r for r in m["rules"]}
    assert [r["n"] for r in m["rules"]] == [1, 2, 3, 4, 5, 6]
    assert rules["sub_split"]["people"] == 3 and rules["hod"]["people"] == 1
    assert sum(r["people"] for r in m["rules"]) == 6                       # every employee is decided by exactly one rule
    lead = next(r for r in m["recipients"] if r["key"] == "lead.a@example.com")
    assert {p["code"] for p in lead["people"]} >= {"T1", "T2"} and lead["bcc"] == ["hr.head@example.com"]
    held = {x["code"] for x in m["to_fix"]}
    assert "C1" in held                                                     # held for HR, never sent to an assumed person
    not_in = {x["code"]: x["reason"] for x in m["not_in_email"]}
    assert "switched off" in not_in["D1"] and "C1" not in not_in     # Director report off; C1 is in the HR exception email
    assert all("@" not in x["reason"] for x in m["not_in_email"])


def test_field_sales_map_lists_team_heads_exclusions_and_problems(settings, engine, tmp_path):
    with session_scope(engine) as s:
        s.add_all([
            SalesEmployee(code="SL001", name="ASHA FIELD", manager_name="Lead One", manager_email="lead.one@example.com",
                          hod_name="Head One", hod_email="head.one@example.com", zone="Z1", designation="SO", status="ACTIVE"),
            SalesEmployee(code="SL002", name="BINA FIELD", manager_name="Lead One", manager_email="lead.one@example.com",
                          hod_name="Head One", hod_email="head.one@example.com", zone="Z1", designation="SR", status="ACTIVE"),
            SalesEmployee(code="SL003", name="CHARU NOLEAD", hod_name="Head One", hod_email="head.one@example.com", status="ACTIVE"),
            SalesEmployee(code="VACANT1", name="Vacant", manager_email="lead.one@example.com", status="ACTIVE"),
            SalesEmployee(code="SL009", name="Gone Person", status="LEFT"),
        ])
        save_email(s, SalesEmail(levels=["manager", "hod"], always_cc=["cc.all@example.com"], always_bcc=["cc.all@example.com", "b@example.com"],
                                 recipient_cc={"head.one@example.com": ["cc.head@example.com"]}, query_contact="hr.desk@example.com"), "t")
    with _app(settings, engine, tmp_path) as c:
        m = c.get("/api/v1/routing/map?module=FS").json()
        assert c.get("/api/v1/routing/map?module=XX").status_code == 422
    assert m["glance"]["staff_active"] == 4 and m["glance"]["staff_left"] == 1
    lead = next(r for r in m["recipients"] if r["key"] == "lead.one@example.com")
    assert lead["role"] == "Team head" and [p["code"] for p in lead["people"]] == ["SL001", "SL002"]
    assert lead["cc"] == ["cc.all@example.com"] and lead["bcc"] == ["b@example.com"]           # CC wins over BCC for one address
    assert next(r for r in m["recipients"] if r["key"] == "head.one@example.com")["cc"] == ["cc.head@example.com"]
    assert m["glance"]["always_cc"] == ["cc.all@example.com"] and any("query contact line" in n for n in m["notes"])
    assert {"code": "VACANT1", "name": "Vacant", "group": "", "reason": "Excluded code (Field Sales settings)"} in m["not_in_email"]
    assert any(x["code"] == "SL003" and x["issue"] == "NO_SUB_SPLIT_ID" for x in m["to_fix"])
    assert {r["key"]: r["people"] for r in m["rules"]}["excluded"] == 1
