"""Phase P9 analytics API: Head Office, field sales and workforce, from the modules' own stored summaries."""

from __future__ import annotations

from datetime import date, timedelta

import httpx
from fastapi.testclient import TestClient

from api.main import create_app
from daily import service as m1
from database.connection import session_scope
from demo.synthetic import build_permission_xlsx, build_summary_xlsx
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.client import PocketHRMSClient
from integrations.pockethrms.sync import sync_employees
from sales import service as m2
from tests.integration.test_sales import attendance_csv, calls_csv, eod_csv, staffed  # noqa: F401 (fixture)

END = date(2026, 11, 13)                                         # a Friday


def _app(settings, engine):
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "none"})})
    return TestClient(create_app(local, engine), base_url="http://localhost")


def _five_weeks(engine, settings):
    from daily import employees as emp
    from demo.synthetic import build_master_xlsx
    with session_scope(engine) as s:
        emp.import_rows(s, emp.read_master_file("m.xlsx", build_master_xlsx()), "t")
        d = END - timedelta(weeks=5)
        while d <= END:
            if d.weekday() < 5:
                m1.process_files(s, settings, [("s.xlsx", build_summary_xlsx(d)), ("p.xlsx", build_permission_xlsx(d))], "t")
            d += timedelta(days=1)


def test_head_office_trend_comparison_weekday_heatmap_and_forecast(settings, engine):
    _five_weeks(engine, settings)
    with _app(settings, engine) as c:
        a = c.get("/api/v1/analytics/attendance", params={"days": 14}).json()
        assert a["to"] == END.isoformat() and len(a["days"]) == 10                   # weekdays only, as processed
        assert all(d["attendance_pct"] is not None for d in a["days"])
        assert a["previous_period"]["days"] == 10 and set(a["summary"]) == {"attendance_pct", "absent", "late", "missing_punch"}
        s = a["summary"]["attendance_pct"]
        assert s["change"] == round(s["current"] - s["previous"], 1)
        assert [w["weekday"] for w in a["weekday"]] == ["Mon", "Tue", "Wed", "Thu", "Fri"]
        hm = a["heatmap"]
        assert hm["groups"] and len(hm["values"][0]) == len(hm["dates"]) == 10
        f = a["forecast"]
        assert f["available"] and f["points"][0]["date"] == "2026-11-16"             # next Monday, weekend skipped
        assert all(0 <= p["low"] <= p["value"] <= p["high"] <= 100 for p in f["points"])
        assert f["backtest"]["days"] > 0
        scopes = c.get("/api/v1/analytics/scopes").json()
        hod = next(x for x in scopes if x["kind"] == "hod")
        one = c.get("/api/v1/analytics/attendance", params={"days": 14, "scope": hod["value"]}).json()
        assert one["heatmap"] is None and len(one["days"]) == 10
        assert c.get("/api/v1/analytics/attendance", params={"scope": "HOD:Nobody"}).status_code == 422
        assert c.get("/api/v1/analytics/attendance", params={"from": "2026-11-10", "to": "2026-11-01"}).status_code == 422
        assert c.get("/api/v1/analytics/attendance", params={"from": "2024-01-01", "to": "2026-11-13"}).status_code == 422


def test_forecast_is_withheld_without_history(settings, engine):
    with session_scope(engine) as s:
        m1.process_files(s, settings, [("s.xlsx", build_summary_xlsx(END))], "t")
    with _app(settings, engine) as c:
        f = c.get("/api/v1/analytics/attendance").json()["forecast"]
    assert f["available"] is False and f["points"] == [] and f["reason"]


def test_sales_analytics_and_incomplete_days(settings, staffed):  # noqa: F811
    with session_scope(staffed) as s:
        m2.process(s, [("a.csv", attendance_csv()), ("e.csv", eod_csv()), ("c.csv", calls_csv())], "t")
        m2.process(s, [("a.csv", attendance_csv("2026-11-19"))], "t")
    with _app(settings, staffed) as c:
        a = c.get("/api/v1/analytics/sales", params={"days": 7}).json()
    assert [d["date"] for d in a["days"]] == ["2026-11-18", "2026-11-19"] and a["incomplete_days"] == 1
    assert a["days"][0]["attendance_pct"] == 68.8 and a["forecast"]["available"] is False


def test_workforce_movement_from_pocket_dates(settings, engine, monkeypatch):
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    emp = [{"Code": "A1", "FName": "A", "Category": "Plant", "EmpStatus": "Live", "DateOfJoining": "2026-09-15T00:00:00"},
           {"Code": "A2", "FName": "B", "Category": "Plant", "EmpStatus": "Live", "DateOfJoining": "2025-01-10T00:00:00"},
           {"Code": "A3", "FName": "C", "Category": "Head Office", "EmpStatus": "Resignation", "DateOfJoining": "2024-05-01T00:00:00", "LastWorkingDate": "2026-10-20T00:00:00"},
           {"Code": "A4", "FName": "D", "Category": "Head Office", "EmpStatus": "Live"}]
    client = PocketHRMSClient(auth=AuthenticationManager(token="unit-test-token"), backoff_seconds=0.0,
                              transport=httpx.MockTransport(lambda r: httpx.Response(200, json=emp)))
    with session_scope(engine) as s:
        sync_employees(s, "t", client=client)
        from analytics import service
        w = service.workforce(s, months=3, today=date(2026, 11, 28))
    by = {m["month"]: m for m in w["months"]}
    assert list(by) == ["2026-09", "2026-10", "2026-11"]
    assert by["2026-09"]["joiners"] == 1 and by["2026-10"]["leavers"] == 1
    assert by["2026-09"]["headcount"] == 3 and by["2026-10"]["headcount"] == 2           # A3 left on 20 Oct
    assert w["joining_date_coverage"] == 75.0 and w["active"] == 3
    with _app(settings, engine) as c:
        assert c.get("/api/v1/analytics/workforce", params={"months": 2}).status_code == 422
