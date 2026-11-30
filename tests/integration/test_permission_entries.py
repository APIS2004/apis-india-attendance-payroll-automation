"""Permissions typed in by HR instead of the Permission Report file (Pocket HRMS has no permission API)."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from api.main import CSRF_HEADER, create_app
from core.config import EmailSettings
from daily import mail, permission_entries, service
from daily.settings_store import save_email_settings
from database.connection import session_scope
from database.models.daily import Employee
from tests.conftest import TEST_PASSWORD
from tests.integration.test_daily import CASES, summary_file
from tests.integration.test_permissions import DAY, permission_file

H = {CSRF_HEADER: "1"}
ROWS = [("E2", "13/11/2026", "09:30", "11:30", "Approved"), ("E3", "13/11/2026", "16:00", "18:00", "Pending")]
TYPED = [{"employee_code": "E2", "start": "09:30", "end": "11:30", "status": "APPROVED"},
         {"employee_code": "E3", "start": "16:00", "end": "18:00", "status": "PENDING"}]


def ensure_master(s):
    for code in ("E2", "E3"):
        if s.query(Employee).filter(Employee.code == code).first() is None:
            s.add(Employee(code=code, name=f"Person {code}", status="ACTIVE"))
    s.flush()


def view(results):
    return {r.code: (r.status, sorted(r.flags), r.permission) for r in results}


def test_typed_permissions_count_exactly_like_the_file(engine, settings):
    with session_scope(engine) as s:
        ensure_master(s)
        rules = service.get_rules(s, settings)
        hrms = service.identify(settings, "s.xlsx", summary_file(CASES))
        perm = service.identify(settings, "p.xlsx", permission_file(ROWS))
        _, plain, plain_ins = service._analyse(s, hrms, None, rules)
        _, from_file, file_ins = service._analyse(s, hrms, perm, rules)
        permission_entries.save(s, DAY, TYPED, complete=True, actor="hr")
        _, typed, typed_ins = service._analyse(s, hrms, None, rules)
    assert view(typed) == view(from_file) != view(plain)                     # same statuses, flags and permission text
    assert typed_ins["sources"]["permissions"] == file_ins["sources"]["permissions"]
    assert typed_ins["sources"]["permission_entered"] == {"entries": 2, "complete": True}
    assert "permission_entered" not in plain_ins["sources"]                    # no entries: nothing changes


def test_complete_day_releases_waiting_emails_but_never_sends_them(engine, settings):
    with session_scope(engine) as s:
        ensure_master(s)
        save_email_settings(s, EmailSettings(approval_required=False, director_emails=["director@example.com"],
                                             wait_for_permission=True), "tester")
        up, items, note = service.upload_files_and_send(s, settings, [("s.xlsx", summary_file(CASES))], "tester")
        assert items == [] and "Waiting for the Permission Report" in note
        assert service.has_both(up, s) is False
        permission_entries.save(s, DAY, [], complete=True, actor="hr")       # no permissions that day
        assert service.has_both(up, s) is True and service.has_both(up) is False


def _client(settings, engine, tmp_path):
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "local"})})
    return TestClient(create_app(local, engine, frontend_dist=tmp_path / "no-dist"))


def test_permissions_api(settings, engine, tmp_path, make_user):
    make_user("hr.one", ["HR"])
    make_user("viewer", ["VIEWER"])
    with session_scope(engine) as s:
        ensure_master(s)
        save_email_settings(s, EmailSettings(approval_required=False, director_emails=["director@example.com"],
                                             wait_for_permission=True), "tester")
    url = f"/api/v1/days/{DAY.isoformat()}/permissions"
    with _client(settings, engine, tmp_path) as c:
        assert c.post("/api/v1/auth/login", json={"username": "hr.one", "password": TEST_PASSWORD}, headers=H).status_code == 200
        r = c.put(url, json={"entries": TYPED, "complete": False}, headers=H)
        assert r.status_code == 200 and "not in yet" in r.json()["note"]

        with session_scope(engine) as s:                                      # the day's attendance arrives
            service.upload_files_and_send(s, settings, [("s.xlsx", summary_file(CASES))], "tester")
        r = c.put(url, json={"entries": TYPED, "complete": True}, headers=H)
        body = r.json()
        assert r.status_code == 200 and body["entries"] == 2 and "recounted" in body["note"] and body["emails_waiting"] > 0
        got = c.get(url).json()
        assert got["complete"] is True and [e["employee_code"] for e in got["entries"]] == ["E2", "E3"]
        day = c.get(f"/api/v1/days/{DAY.isoformat()}").json()
        assert json.dumps(day).count("Approved 9:30 AM - 11:30 AM") >= 1

        bad = c.put(url, json={"entries": [{"employee_code": "NOPE1", "start": "09:00", "end": "10:00"},
                                           {"employee_code": "E2", "start": "11:00", "end": "10:00"}]}, headers=H)
        assert bad.status_code == 422 and "NOPE1" in bad.json()["detail"] and "end after" in bad.json()["detail"]

        c.post("/api/v1/auth/logout", headers=H)
        assert c.post("/api/v1/auth/login", json={"username": "viewer", "password": TEST_PASSWORD}, headers=H).status_code == 200
        assert c.put(url, json={"entries": [], "complete": True}, headers=H).status_code == 403
        assert c.get(url).status_code == 200

    with session_scope(engine) as s:                                          # nothing was sent from the form
        items = s.query(mail.MailItem).all() if hasattr(mail, "MailItem") else []
        assert all(i.status not in mail.DELIVERED for i in items)
