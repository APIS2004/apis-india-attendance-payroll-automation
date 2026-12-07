"""Phase P5: a Bizom day is complete only with all three reports (decision D3), and every Bizom person is matched to the
Pocket HRMS employee master with an exception queue - nobody is dropped. Synthetic data only."""

from __future__ import annotations

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from api.main import CSRF_HEADER, create_app
from command_centre import service as cc
from database.connection import session_scope
from database.models.sales import SalesEmployeeDay
from database.models.staff import PocketEmployee
from sales import mail, pocket_match, service
from tests.integration.test_sales import D, attendance_csv, calls_csv, eod_csv, staffed  # noqa: F401  (fixture)

H = {CSRF_HEADER: "1"}
DAY = date(2026, 11, 18)
ALL3 = lambda: [("a.csv", attendance_csv()), ("e.csv", eod_csv()), ("c.csv", calls_csv())]  # noqa: E731


def _pocket(s, code, name, category="Sales", status="Live", active=True, missing=None):
    s.add(PocketEmployee(code=code, name=name, category=category, emp_status=status, is_active=active, missing_since=missing,
                         raw_hash=code))


@pytest.fixture
def pocket(staffed):  # noqa: F811
    with session_scope(staffed) as s:
        _pocket(s, "SL00001", "Asha Field")                       # matched
        _pocket(s, "SL00002", "Bina Lathe")                       # matched, name differs (information only)
        _pocket(s, "SL00003", "Chetan Ghost", status="Resigned", active=False)
        _pocket(s, "SL00004", "Divya Leave", category="Staff")
        _pocket(s, "SL00005", "Esha Off", missing=date(2026, 11, 10))   # no longer returned by Pocket HRMS
    return staffed


def test_partial_day_is_saved_incomplete_without_emails_then_completed(staffed):  # noqa: F811
    with session_scope(staffed) as s:
        up = service.process(s, [("a.csv", attendance_csv()), ("e.csv", eod_csv())], "tester")
        sm = json.loads(up.summary)
        assert sm["complete"] is False and sm["missing_reports"] == ["6472"]
        assert sm["reports"] == {"20447": True, "4218": True, "6472": False}
        assert not service.is_complete(up) and mail.items_for(s, DAY) == []                       # saved, no emails
        assert s.query(SalesEmployeeDay).filter_by(upload_id=up.upload_id).count() == 9            # the day is still counted
        up2 = service.process(s, ALL3(), "tester")                                                  # no "replace" needed
        assert service.is_complete(up2) and json.loads(up2.summary)["missing_reports"] == []
        assert len(mail.items_for(s, DAY)) == 6                                                     # emails only once complete
        with pytest.raises(service.AlreadyUploaded):                                                # a complete day needs replace
            service.process(s, ALL3(), "tester")


def test_days_stored_before_the_rule_are_judged_by_their_files(staffed):  # noqa: F811
    with session_scope(staffed) as s:
        up = service.process(s, ALL3(), "tester")
        sm = json.loads(up.summary)
        del sm["complete"]
        up.summary = json.dumps(sm)
        assert service.is_complete(up)
        up.calls_file = None
        assert not service.is_complete(up)


def test_inbox_keeps_files_until_the_day_is_complete(staffed, settings):  # noqa: F811
    from sales import jobs
    inbox = jobs.inbox_dir(settings)
    inbox.mkdir(parents=True, exist_ok=True)
    (inbox / "Attendancereport.csv").write_bytes(attendance_csv())
    (inbox / "EOD.csv").write_bytes(eod_csv())
    r = jobs.run_daily(settings, staffed, DAY, trigger="TEST", actor="tester")
    assert r["status"] == "PARTIAL" and r["incomplete"] == ["6472"] and "no emails are prepared" in r["problem"]
    assert (inbox / "Attendancereport.csv").exists() and (inbox / "EOD.csv").exists()
    again = jobs.run_daily(settings, staffed, DAY, trigger="TEST", actor="tester")              # unchanged files: not recounted
    assert again["status"] == "PARTIAL" and again["processed"] == []
    (inbox / "Calls.csv").write_bytes(calls_csv())                                               # the missing report arrives
    done = jobs.run_daily(settings, staffed, DAY, trigger="TEST", actor="tester")
    assert done["status"] == "SUCCESS" and not list(inbox.glob("*.csv"))                        # raw files removed once used
    with session_scope(staffed) as s:
        assert len(mail.items_for(s, DAY)) == 6


def test_pocket_matching_outcomes_and_no_one_dropped(pocket):
    with session_scope(pocket) as s:
        up = service.process(s, ALL3(), "tester")
        pm = json.loads(up.summary)["pocket_match"]
        assert pm["available"] is True and pm["matched"] == 2 and pm["unmatched"] == 7
        assert pm["counts"] == {"MATCHED": 2, "NAME_DIFFERS": 1, "INACTIVE_IN_POCKET": 2, "NOT_SALES_CATEGORY": 1, "NOT_IN_POCKET": 4}
        by = {e["code"]: e for e in pm["exceptions"]}
        assert by["SL00002"]["reason"] == "NAME_DIFFERS" and by["SL00002"]["pocket_name"] == "Bina Lathe"
        assert by["SL00003"]["reason"] == "INACTIVE_IN_POCKET" and by["SL00003"]["pocket_status"] == "Resigned"
        assert by["SL00005"]["reason"] == "INACTIVE_IN_POCKET"                                      # missing from Pocket HRMS
        assert by["SL00004"]["reason"] == "NOT_SALES_CATEGORY" and by["SL00004"]["pocket_category"] == "Staff"
        assert {c for c, e in by.items() if e["reason"] == "NOT_IN_POCKET"} == {"SL00006", "SL00007", "SL00008", "SL09999"}
        assert "SL00001" not in by
        assert all("fraud" not in e["explanation"].lower() for e in pm["exceptions"])
        # every person of the day is accounted for: matched (incl. name differs) + unmatched
        assert pm["matched"] + pm["unmatched"] == s.query(SalesEmployeeDay).filter_by(upload_id=up.upload_id).count()


def test_matching_never_changes_counts_or_emails(pocket):
    """Golden check: the same complete day gives the same counts, rows and emails with and without Pocket HRMS data."""
    def run(replace):
        with session_scope(pocket) as s:
            up = service.process(s, ALL3(), "tester", replace=replace)
            sm = json.loads(up.summary)
            rows = {r.code: (r.status, r.flags) for r in service.rows_for(s, up.upload_id)}
            items = sorted((i.recipient_key, i.status, tuple(json.loads(i.content)["codes"])) for i in mail.items_for(s, DAY))
            return (sm["attendance_pct"], sm["counts"], rows, items), sm["pocket_match"]["available"]
    with_pocket, available = run(False)
    assert available is True and with_pocket[0] == 68.8 and len(with_pocket[3]) == 6
    with session_scope(pocket) as s:
        s.query(PocketEmployee).delete()
    without, available = run(True)                       # unsent emails are superseded and planned again
    assert available is False and without == with_pocket


def test_pocket_exceptions_api_and_command_centre(pocket, settings, tmp_path):
    with TestClient(create_app(settings, pocket, frontend_dist=tmp_path / "x")) as api:
        files = [("files", (n, b, "text/csv")) for n, b in (("Attendancereport.csv", attendance_csv()), ("EOD.csv", eod_csv()),
                                                             ("Calls.csv", calls_csv()))]
        assert api.post("/api/v1/sales/upload", headers=H, files=files).status_code == 200
        j = api.get(f"/api/v1/sales/days/{D}/pocket-exceptions").json()
        assert j["complete"] is True and j["missing_reports"] == [] and len(j["exceptions"]) == 8
        c = api.get(f"/api/v1/sales/days/{D}/pocket-exceptions?format=csv")
        assert c.status_code == 200 and c.headers["content-type"].startswith("text/csv")
        lines = c.text.lstrip("﻿").strip().splitlines()
        assert lines[0].startswith("Date,Employee code,Reason") and len(lines) == 9
        assert api.get(f"/api/v1/sales/days/{D}/pocket-exceptions?format=xml").status_code == 422
        assert api.get("/api/v1/sales/days/2026-01-01/pocket-exceptions").status_code == 404
    with session_scope(pocket) as s:
        sales = cc.sales_summary(s)
        assert sales["latest"]["pocket_match"] == {"available": True, "matched": 2, "unmatched": 7,
                                                   "counts": {"MATCHED": 2, "NAME_DIFFERS": 1, "INACTIVE_IN_POCKET": 2,
                                                              "NOT_SALES_CATEGORY": 1, "NOT_IN_POCKET": 4}}
        body = cc.summary(s, token_configured=False)
        item = {i["key"]: i for i in body["attention"]}["sales_pocket_unmatched"]
        assert item["count"] == 7 and item["link"] == f"/sales/report?start={D}&end={D}" and "Pocket HRMS" in item["source"]


def test_matching_skipped_when_pocket_is_empty(staffed):  # noqa: F811
    with session_scope(staffed) as s:
        res = pocket_match.match_people(s, [("SL00001", "Asha Field")])
        assert res["available"] is False and res["exceptions"] == []
        body = cc.summary(s, token_configured=False)
        assert "sales_pocket_unmatched" not in {i["key"] for i in body["attention"]}


def test_exception_csv_never_hands_excel_a_formula(pocket, settings, tmp_path):
    with session_scope(pocket) as s:
        _pocket(s, "SL00006", '=HYPERLINK("http://x")', category="Staff")       # hostile value from a source system
    with TestClient(create_app(settings, pocket, frontend_dist=tmp_path / "x")) as api:
        files = [("files", (n, b, "text/csv")) for n, b in (("Attendancereport.csv", attendance_csv()), ("EOD.csv", eod_csv()),
                                                             ("Calls.csv", calls_csv()))]
        assert api.post("/api/v1/sales/upload", headers=H, files=files).status_code == 200
        text = api.get(f"/api/v1/sales/days/{D}/pocket-exceptions?format=csv").text
    line = next(x for x in text.splitlines() if x.startswith(f"{D},SL00006,"))
    assert "'=HYPERLINK" in line and ',=HYPERLINK' not in line
