"""Workforce360 end to end through the API: preview and import of the daily working-hours sheet, the data checks, the
workforce master matched against Pocket HRMS, the label map, replacing dates, and permissions. Synthetic data only."""

from __future__ import annotations

import io
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import func, select

from api.main import CSRF_HEADER, create_app
from database.connection import session_scope
from database.models.staff import PocketEmployee
from database.models.workforce360 import WfHoursEntry
from tests.conftest import TEST_PASSWORD
from workforce360.sheet import parse_shift

H = {CSRF_HEADER: "1"}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
HEADER = ["Date", "Department", "Name", "Emp. No.", "Designation", "Shift time", "Shift Hours", "Extra Hours",
          "Total Working Hours", "REMARK"]


def sheet(rows: list[list]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(HEADER)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def d(day: int, month: int = 11) -> datetime:
    return datetime(2026, month, day)


NOVEMBER = [
    [d(1), "FILLING", "Test Person A", "TK12", "Worker", "08:00 to 06:00", 8.5, 1.5, 10, None],
    [d(1), "Quality", "Test Person B", 5001, "Worker ", "8:30AM to 7:00PM", 8.5, 2, 10.5, None],
    [d(1), "QUALITY", "Test Person C", "C501", "Operator", "07:00 to 07:00", 8.5, 3, 3, "SUNDAY"],      # total = extra
    [d(2), "FILLING", "Test Person A", "TK12", "Worker", "08:00 to 06:00", 8.5, 2, 10.5, None],
    [d(2), "FILLING", "Test Person A", "TK12", "Worker", "08:00 to 06:00", 8.5, 2, 10.5, None],          # same day twice
    [d(2), "Wed", "Test Person D", None, "Worker", "two shifts 8 to 2 and 3 to 9", 8.5, 1, 9.5, None],   # no id, shift
    [d(2), "FILLING", "Test Person E", 5001, "Worker", "09:00 TO 05:30", 8.5, 1, "10..5", None],        # id two names
    [None, "", None, None, None, None, None, None, None, None],                                         # empty: ignored
    [None, "FILLING", "No Date", 7, "Worker", "08:00 to 06:00", 8.5, 1, 9.5, None],                     # skipped
]


@pytest.fixture
def app(settings, engine, make_user):
    make_user("hr1", ["HR"])
    make_user("admin1", ["ADMIN"])
    make_user("viewer1", ["VIEWER"])
    with session_scope(engine) as s:
        s.add(PocketEmployee(code="TK00012", name="Test Person A", emp_status="Active", is_active=True, raw_hash="x",
                             category="Plant", department="Filling"))
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "local"})})
    return create_app(local, engine)


def login(c: TestClient, user: str) -> None:
    c.post("/api/v1/auth/logout", headers=H)
    r = c.post("/api/v1/auth/login", json={"username": user, "password": TEST_PASSWORD}, headers=H)
    assert r.status_code == 200, r.text


def upload(c: TestClient, content: bytes, path: str = "/api/v1/workforce360/import", **data):
    return c.post(path, headers=H, files={"file": ("Daily Incentive Data.xlsx", content, XLSX)}, data=data)


def test_shift_text_is_read_on_a_twelve_hour_clock():
    assert parse_shift("08:00 to 06:00") == ("08:00", "18:00", 10.0)
    assert parse_shift("8:30AM to 7:00PM") == ("08:30", "19:00", 10.5)
    assert parse_shift("08:30 PM To 05:00 AM") == ("20:30", "05:00", 8.5)
    assert parse_shift("08:00 TO 0630") == ("08:00", "18:30", 10.5)
    assert parse_shift("8: 30 AM to 6:00 PM") == ("08:30", "18:00", 9.5)
    assert parse_shift("05:10 Am To 02:10 PM 08:30 PM To 05:00 AM") == (None, None, None)


def test_preview_import_checks_master_and_overview(app, engine):
    with TestClient(app, base_url="http://localhost") as c:
        login(c, "hr1")
        content = sheet(NOVEMBER)
        p = upload(c, content, "/api/v1/workforce360/import/preview")
        assert p.status_code == 200, p.text
        p = p.json()
        assert p["rows"] == 7 and p["skipped_count"] == 1 and p["people"] == 3 and p["on_roll"] == 1
        assert p["period_from"] == "2026-11-01" and p["period_to"] == "2026-11-02" and p["no_id_rows"] == 1
        flags = {f["flag"]: f["rows"] for f in p["flags"]}
        assert flags == {"NO_ID": 1, "DUPLICATE_DAY": 2, "ID_MANY_NAMES": 2, "TOTAL_IS_EXTRA": 1,
                         "HOURS_NOT_NUMBER": 1, "SHIFT_UNCLEAR": 1}
        with session_scope(engine) as s:                                     # preview saves nothing
            assert s.scalar(select(func.count()).select_from(WfHoursEntry)) == 0

        r = upload(c, content)
        assert r.status_code == 200, r.text
        assert r.json()["rows"] == 7 and r.json()["workers"] == 3 and r.json()["replaced"] == 0
        again = upload(c, content)
        assert again.status_code == 409 and "imported before" in again.json()["detail"]

        workers = {w["source_id"]: w for w in c.get("/api/v1/workforce360/workers").json()["rows"]}
        assert workers["TK12"]["employment"] == "ON_ROLL" and workers["TK12"]["pocket_code"] == "TK00012"
        assert workers["5001"]["employment"] == "NOT_IN_POCKET" and workers["C501"]["employment"] == "NOT_IN_POCKET"
        assert workers["TK12"]["workforce_id"].startswith("WF-") and workers["TK12"]["days"] == 2

        detail = c.get(f"/api/v1/workforce360/workers/{workers['TK12']['workforce_id']}").json()
        assert detail["pocket"]["code"] == "TK00012" and detail["months"][0]["days"] == 2

        o = c.get("/api/v1/workforce360/overview").json()
        assert o["month"] == "2026-11"
        k = o["kpis"]
        assert k["people"] == 3 and k["on_roll"] == 1 and k["not_in_pocket"] == 2 and k["worker_days"] == 7
        assert k["extra_hours"] == 12.5 and k["flagged_rows"] == 6 and k["no_id_rows"] == 1
        depts = {x["department"]: x for x in o["by_department"]}
        assert depts["Quality"]["worker_days"] == 2                         # "Quality" and "QUALITY" are one label
        assert "Wed" in depts and not depts["Wed"]["confirmed"]             # shown as written until HR decides

        reg = c.get("/api/v1/workforce360/entries", params={"flag": "DUPLICATE_DAY"}).json()
        assert reg["total"] == 2 and all(r["source_id"] == "TK12" for r in reg["rows"])
        assert c.get("/api/v1/workforce360/entries", params={"department": "Quality"}).json()["total"] == 2

        ch = c.get("/api/v1/workforce360/checks").json()
        assert {f["flag"]: f["rows"] for f in ch["flags"]}["NO_ID"] == 1 and ch["labels_unconfirmed"] > 0
        assert len(c.get("/api/v1/workforce360/decisions").json()) >= 10


def test_replacing_dates_keeps_history(app, engine):
    with TestClient(app, base_url="http://localhost") as c:
        login(c, "hr1")
        assert upload(c, sheet(NOVEMBER)).status_code == 200
        newer = sheet([[d(2), "FILLING", "Test Person A", "TK12", "Worker", "08:00 to 06:00", 8.5, 3, 11.5, None]])
        r = upload(c, newer)
        assert r.status_code == 409 and "Replace" in r.json()["detail"]
        r = upload(c, newer, replace="true")
        assert r.status_code == 200 and r.json()["replaced"] == 4            # all four 2-Nov rows
        o = c.get("/api/v1/workforce360/overview").json()
        assert o["kpis"]["worker_days"] == 4                                  # 3 of 1-Nov + 1 new 2-Nov
        statuses = [b["status"] for b in c.get("/api/v1/workforce360/imports").json()]
        assert statuses == ["CURRENT", "PARTLY_REPLACED"]
    with session_scope(engine) as s:
        assert s.scalar(select(func.count()).select_from(WfHoursEntry)) == 8  # nothing deleted


def test_labels_and_permissions(app):
    with TestClient(app, base_url="http://localhost") as c:
        login(c, "viewer1")
        assert c.get("/api/v1/workforce360/overview").status_code == 200
        assert upload(c, sheet(NOVEMBER), "/api/v1/workforce360/import/preview").status_code == 403
        login(c, "hr1")
        assert upload(c, sheet(NOVEMBER)).status_code == 200
        body = {"kind": "DEPARTMENT", "raw": "WED", "label": "Warehouse", "confirmed": True}
        assert c.put("/api/v1/workforce360/labels", json=body, headers=H).status_code == 403
        login(c, "admin1")
        r = c.put("/api/v1/workforce360/labels", json=body, headers=H)
        assert r.status_code == 200 and r.json()["label"] == "Warehouse"
        depts = {x["department"]: x for x in c.get("/api/v1/workforce360/overview").json()["by_department"]}
        assert "Warehouse" in depts and depts["Warehouse"]["confirmed"] and "Wed" not in depts
        slugs = {p["slug"] for p in c.get("/api/v1/auth/me").json()["navigation"]}
        assert {"workforce360", "workforce360-register", "workforce360-workers", "workforce360-checks",
                "workforce360-import"} <= slugs


def test_wrong_files_are_refused(app):
    with TestClient(app, base_url="http://localhost") as c:
        login(c, "hr1")
        r = c.post("/api/v1/workforce360/import/preview", headers=H, files={"file": ("x.pdf", b"%PDF", "application/pdf")})
        assert r.status_code == 422
        wb = Workbook()
        wb.active.append(["Something", "Else"])
        buf = io.BytesIO()
        wb.save(buf)
        r = upload(c, buf.getvalue(), "/api/v1/workforce360/import/preview")
        assert r.status_code == 422 and "header" in r.json()["detail"]
