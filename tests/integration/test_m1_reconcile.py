"""Phase P6: Module 1 on Module 3. The uploaded day is checked against Pocket HRMS (identity + punches) through the
workforce service; Module 1's counting, recipients and emails stay identical (decision D2, golden check). Synthetic data."""

from __future__ import annotations

import json
from datetime import date

import httpx
from fastapi.testclient import TestClient

from api.main import create_app
from command_centre import service as cc
from daily import mail, reconcile
from daily import service as m1
from database.connection import session_scope
from database.models.daily import DayUpload
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.client import PocketHRMSClient
from integrations.pockethrms.sync import sync_attendance, sync_employees
from tests.integration.test_daily import CASES, summary_file

DAY = date(2026, 11, 13)


def _client(emp, att):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=emp if "GetEmployeeMasterfiltered" in str(request.url) else att)
    return PocketHRMSClient(auth=AuthenticationManager(token="unit-test-token"), transport=httpx.MockTransport(handler), backoff_seconds=0.0)


def _emp(code, name, category, status="Live"):
    return {"Code": code, "FName": name, "Department": "IT", "Category": category, "Location": "HO", "HOD": "H", "EmpStatus": status}


def _punch(code, i, o):
    return {"EmployeeCode": code, "EmployeeName": "x", "Date": "13/11/2026", "InTime": i, "OutTime": o, "EarlyTime": "-", "LateTime": "-",
            "TotalWorkingHrs": "-", "OTHours": "-", "NormalWorkingHours": "-", "NormalWorkingHoursWOHO": "-"}


EMPLOYEES = [_emp("E1", "Present OnTime", "Head Office"), _emp("E2", "Late Arrivl", "Head Office"),
             _emp("E3", "Left Early", "Head Office"), _emp("E4", "One Punch", "Plant", status="Resignation")]
PUNCHES = [_punch("E1", "09:10", "18:30"), _punch("E2", "11:20", "19:30"), _punch("E3", "09:00", "17:00"),
           _punch("E4", "09:05", "Unswiped"), _punch("E5", "08:55", "18:00"), _punch("GHOST1", "-", "-")]


def _sync(s, monkeypatch):
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    sync_employees(s, "t", client=_client(EMPLOYEES, []))
    sync_attendance(s, DAY, DAY, "t", client=_client(EMPLOYEES, PUNCHES))


def _up(s):
    return s.query(DayUpload).filter_by(report_date=DAY, is_current=True).one()


def test_nothing_to_compare_before_pocket_is_synchronised(settings, engine):
    with session_scope(engine) as s:
        m1.upload_files_and_send(s, settings, [("AttendanceSummary.xlsx", summary_file(CASES))], "tester")
        rec = reconcile.reconcile_day(s, _up(s))
    assert rec["identity"]["available"] is False and rec["punches"]["available"] is False
    assert rec["identity"]["items"] == [] and rec["punches"]["items"] == [] and rec["employees"] == 9


def test_identity_and_punch_reconciliation(settings, engine, monkeypatch):
    with session_scope(engine) as s:
        m1.upload_files_and_send(s, settings, [("AttendanceSummary.xlsx", summary_file(CASES))], "tester")
        _sync(s, monkeypatch)
        rec = reconcile.reconcile_day(s, _up(s))
    idn = rec["identity"]
    assert idn["available"] and idn["checked"] == 9
    assert idn["counts"] == {"NOT_IN_POCKET": 5, "NAME": 1, "CATEGORY": 1, "INACTIVE_IN_POCKET": 1}
    by = {(i["code"], i["kind"]): i for i in idn["items"]}
    assert by[("E2", "NAME")]["pocket_value"] == "Late Arrivl" and by[("E3", "CATEGORY")]["file_value"] == "Plant"
    assert {c for c, k in by if k == "NOT_IN_POCKET"} == {"E5", "E6", "E7", "E8", "E9"}
    assert ("E1", "NAME") not in by
    pn = rec["punches"]
    assert pn["available"] and pn["counts"] == {"MATCH": 2, "IN_DIFFERS": 1, "OUT_DIFFERS": 1, "ONLY_IN_API": 1, "NOT_IN_API": 4}
    p = {i["code"]: i for i in pn["items"]}
    assert p["E2"]["kind"] == "IN_DIFFERS" and p["E2"]["in_minutes"] == -5
    assert p["E3"]["kind"] == "OUT_DIFFERS" and p["E3"]["out_minutes"] == -60
    assert p["E5"]["kind"] == "ONLY_IN_API" and p["E5"]["status"] == "ABSENT"         # shown, the day's status is not changed
    assert "E1" not in p and "E4" not in p                                              # single punch on both sides: same
    assert pn["api_only_codes"] == ["GHOST1"]
    text = json.dumps(rec).lower()
    assert "fraud" not in text and "misconduct" not in text


def test_module_1_outputs_identical_with_and_without_pocket(settings, engine, monkeypatch):
    """Golden check (D2): statuses, counts, insights, recipients, subjects and email bodies do not depend on Pocket HRMS."""
    def snapshot(s):
        up = _up(s)
        items = sorted(mail.items_for(s, DAY), key=lambda i: i.recipient_key)
        bodies = [(i.recipient_key, i.subject, i.status, mail.render(s, settings, i)[1]) for i in items]
        return (m1.rows_for(s, up.upload_id), json.loads(up.insights)["scopes"], bodies)
    with session_scope(engine) as s:
        m1.upload_files_and_send(s, settings, [("AttendanceSummary.xlsx", summary_file(CASES))], "tester")
        before = snapshot(s)
        _sync(s, monkeypatch)
        m1.recalculate(s, settings, DAY, "tester")
        after = snapshot(s)
    assert before[0] == after[0] and before[1] == after[1]
    assert [b[:2] for b in before[2]] == [a[:2] for a in after[2]] and len(before[2]) > 0
    assert [b[3] for b in before[2]] == [a[3] for a in after[2]]


def test_reconciliation_api_csv_and_command_centre(settings, engine, monkeypatch):
    with session_scope(engine) as s:
        m1.upload_files_and_send(s, settings, [("AttendanceSummary.xlsx", summary_file(CASES))], "tester")
        _sync(s, monkeypatch)
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "none"})})
    with TestClient(create_app(local, engine), base_url="http://localhost") as c:
        j = c.get("/api/v1/days/2026-11-13/reconciliation").json()
        assert j["identity"]["available"] and j["punches"]["available"] and len(j["punches"]["items"]) == 7
        r = c.get("/api/v1/days/2026-11-13/reconciliation?format=csv")
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
        lines = r.text.lstrip("﻿").strip().splitlines()
        assert lines[0].startswith("Date,Check,Employee code") and len(lines) == 1 + 8 + 7
        assert c.get("/api/v1/days/2026-11-13/reconciliation?format=pdf").status_code == 422
        assert c.get("/api/v1/days/2026-01-01/reconciliation").status_code == 404
    with session_scope(engine) as s:
        body = cc.summary(s, token_configured=True)
        item = {i["key"]: i for i in body["attention"]}["m1_punch_differences"]
        assert item["count"] == 7 and item["link"] == "/reports?from=2026-11-13&to=2026-11-13" and "Pocket HRMS" in item["source"]
        assert body["attendance"]["reconciliation"]["counts"]["MATCH"] == 2


def test_reconciliation_requires_sign_in(settings, engine, tmp_path):
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "local"})})
    with TestClient(create_app(local, engine, frontend_dist=tmp_path / "x")) as c:
        assert c.get("/api/v1/days/2026-11-13/reconciliation").status_code == 401
