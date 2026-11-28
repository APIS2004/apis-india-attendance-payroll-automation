"""SEC-05: every Module 2 change leaves an audit entry (who, which route, outcome); reads do not; bodies are never stored."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from sqlalchemy import select

from api.main import CSRF_HEADER, create_app
from database.connection import session_scope
from database.models.audit import UserActivityLog
from tests.integration.test_sales import attendance_csv, calls_csv, eod_csv, staffed  # noqa: F401 (fixture)

H = {CSRF_HEADER: "1"}


def _log(engine, expect=1):
    """Entries are written by a background thread right after the response: wait briefly for them."""
    import time
    for _ in range(100):
        with session_scope(engine) as s:
            if s.query(UserActivityLog).filter_by(action="SALES_CHANGE").count() >= expect:
                break
        time.sleep(0.05)
    with session_scope(engine) as s:
        return [(r.action, r.outcome, r.username, json.loads(r.detail or "{}"))
                for r in s.scalars(select(UserActivityLog).where(UserActivityLog.action == "SALES_CHANGE").order_by(UserActivityLog.activity_id))]


def test_sales_changes_are_audited_reads_are_not(staffed, settings, tmp_path):  # noqa: F811
    with TestClient(create_app(settings, staffed, frontend_dist=tmp_path / "x")) as api:
        files = [("files", (n, b, "text/csv")) for n, b in (("Attendancereport.csv", attendance_csv()), ("EOD.csv", eod_csv()),
                                                             ("Calls.csv", calls_csv()))]
        assert api.post("/api/v1/sales/upload", headers=H, files=files).status_code == 200
        assert api.post("/api/v1/sales/upload", headers=H, files=files).status_code == 409        # refused: still audited
        api.get("/api/v1/sales/days")                                                              # read: not audited
    entries = _log(staffed, 2)
    assert sorted(o for _, o, _, _ in entries) == ["FAILED", "SUCCESS"]                           # order: two threads
    ok = next(e for e in entries if e[1] == "SUCCESS")
    assert ok[3] == {"method": "POST", "route": "/sales/upload", "params": {}, "status": 200}
    assert next(e for e in entries if e[1] == "FAILED")[3]["status"] == 409
    assert ok[2]                                                                                   # the acting user
    assert "Asha" not in json.dumps(entries)                                                       # no file content


def test_path_parameters_recorded(staffed, settings, tmp_path):  # noqa: F811
    with TestClient(create_app(settings, staffed, frontend_dist=tmp_path / "x")) as api:
        api.post("/api/v1/sales/days/2026-11-18/mail/plan", headers=H)
    route = _log(staffed)[-1][3]
    assert route["route"].startswith("/sales/days/{") and "2026-11-18" in route["params"].values()
