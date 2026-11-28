"""Fixes for the 2026-11-28 review report: live Pocket HRMS matching for Bizom days (finding 2), HOD shown with its
source and checked (finding 1), one retention value everywhere and complete purge (finding 3). Synthetic data only."""

from __future__ import annotations

from datetime import date, timedelta

import httpx
from fastapi.testclient import TestClient

from api.main import create_app
from command_centre import service as cc
from daily import employees as emp
from database.connection import session_scope
from database.models.sales import SalesPhoto, SalesPhotoPair
from demo.synthetic import build_master_xlsx
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.client import PocketHRMSClient
from integrations.pockethrms.sync import sync_employees
from sales import photos
from sales import service as m2
import workforce
from tests.integration.test_sales import D, attendance_csv, calls_csv, eod_csv, staffed  # noqa: F401 (fixture)


def _client(rows):
    return PocketHRMSClient(auth=AuthenticationManager(token="unit-test-token"), backoff_seconds=0.0,
                            transport=httpx.MockTransport(lambda r: httpx.Response(200, json=rows)))


def _app(settings, engine):
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "none"})})
    return TestClient(create_app(local, engine), base_url="http://localhost")


def test_bizom_day_uploaded_before_the_first_sync_is_matched_once_pocket_is_synced(settings, staffed, monkeypatch):  # noqa: F811
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    with session_scope(staffed) as s:
        m2.process(s, [("a.csv", attendance_csv()), ("e.csv", eod_csv()), ("c.csv", calls_csv())], "t")   # no Pocket HRMS yet
    with _app(settings, staffed) as c:
        assert c.get(f"/api/v1/sales/days/{D}").json()["summary"]["pocket_match"]["available"] is False
    with session_scope(staffed) as s:
        sync_employees(s, "t", client=_client([{"Code": "SL00001", "FName": "Asha Field", "Category": "Sales", "EmpStatus": "Live"}]))
    with _app(settings, staffed) as c:
        day = c.get(f"/api/v1/sales/days/{D}").json()["summary"]["pocket_match"]
        exc = c.get(f"/api/v1/sales/days/{D}/pocket-exceptions").json()
        cc_pm = c.get("/api/v1/command-centre").json()["sales"]["latest"]["pocket_match"]
    assert day["available"] and day["matched"] == 1 and exc["available"] and exc["matched"] == 1
    assert cc_pm["available"] and cc_pm["matched"] == 1 and cc_pm["unmatched"] == day["unmatched"]     # every screen agrees


def test_hod_shown_with_its_source_and_differences_listed(settings, engine, monkeypatch):
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    with session_scope(engine) as s:
        emp.import_rows(s, emp.read_master_file("m.xlsx", build_master_xlsx()), "t")
        first = s.query(emp.Employee).order_by(emp.Employee.code).first()
        code, hod = first.code, first.hod_name
        sync_employees(s, "t", client=_client([{"Code": code, "FName": first.name, "Category": "Head Office", "EmpStatus": "Live"}]))
    with _app(settings, engine) as c:
        row = next(e for e in c.get("/api/v1/staff/dashboard", params={"q": code, "status": "ALL"}).json()["employees"] if e["code"] == code)
    assert row["hod_name"] is None and row["routing_hod"] == hod                   # Pocket HRMS value kept as is; source shown
    with session_scope(engine) as s:
        kinds = {(x.code, x.kind): x.detail for x in workforce.conflicts(s)}
        assert f"routing master says '{hod}'" in kinds[(code, "HOD")]
        item = {i["key"]: i for i in cc.summary(s, token_configured=True)["attention"]}["conflict_hod"]
        assert item["count"] >= 1 and "HOD" in item["title"]


def test_one_retention_value_everywhere(settings, staffed):  # noqa: F811
    from sales.config import get_rules, save_rules
    with session_scope(staffed) as s:
        r = get_rules(s)
        save_rules(s, r.model_copy(update={"keep_months": 9}), "t")
    with _app(settings, staffed) as c:
        ret = c.get("/api/v1/sales/retention").json()
    assert ret["keep_months"] == 9 and "phone numbers" in ret["never_stored"] and "raw IMEI" in ret["never_stored"]


def test_purge_removes_photo_pairs_with_their_photos(staffed):  # noqa: F811
    old = date(2025, 1, 1)
    with session_scope(staffed) as s:
        a = SalesPhoto(url="https://x/1.jpg", code="SL00001", day=old); b = SalesPhoto(url="https://x/2.jpg", code="SL00002", day=old)
        keep = SalesPhoto(url="https://x/3.jpg", code="SL00003", day=date.today())
        s.add_all([a, b, keep]); s.flush()
        s.add_all([SalesPhotoPair(a_id=a.id, b_id=b.id, points=40), SalesPhotoPair(a_id=b.id, b_id=keep.id, points=12)])
    with session_scope(staffed) as s:
        assert photos.purge(s, date.today() - timedelta(days=30)) == 2
    with session_scope(staffed) as s:
        assert s.query(SalesPhoto).count() == 1 and s.query(SalesPhotoPair).count() == 0
