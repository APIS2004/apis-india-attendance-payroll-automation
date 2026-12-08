"""Head Office automation in API mode, end to end: the 09:30 daily job builds yesterday from Pocket HRMS (no Permission
Report needed, emails as Settings say), and on the 1st HR uploads the month's Permission Report once, which re-fetches the
month, applies the permissions to every day and generates the month-end. In testing, nothing leaves until approval is
switched off, and then only for the test address. Pocket HRMS is faked; synthetic data only."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from api.main import CSRF_HEADER, create_app
from daily import apimode, jobs, mail, month_end
from daily import service as m1
from daily.settings_store import get_email_settings, save_email_settings
from database.connection import session_scope
from database.models.daily import EmployeeDay, JobRun, MailItem
from integrations.pockethrms.daysync import sync_day_status
from integrations.pockethrms.sync import sync_employees
from tests.integration.test_api_mode_p13 import DAY_STATUS, EMPLOYEES, MAPPING, _json
from tests.integration.test_permissions import permission_file

H = {CSRF_HEADER: "1"}
D12, D13 = date(2026, 11, 12), date(2026, 11, 13)
TEST_TO = "hr.test@example.com"


def _status_rows(day: date) -> list[dict]:
    return [{**r, "AttendanceDate": f"{day:%d/%m/%Y}"} for r in DAY_STATUS]


@pytest.fixture
def ho(settings, engine, monkeypatch):
    """Two November days in Pocket HRMS, API mode on, testing mail settings (approval on, test address), 'today' = 1-Dec."""
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    monkeypatch.setattr(jobs, "today_ist", lambda: date(2026, 12, 1))
    refetched: list[tuple[date, date]] = []

    def fake_refetch(session, s, d_from, d_to, actor):
        refetched.append((d_from, d_to))
        return {"status": "SUCCESS", "from": d_from.isoformat(), "to": d_to.isoformat()}

    import integrations.pockethrms.refetch as refetch_mod
    monkeypatch.setattr(refetch_mod, "refetch", fake_refetch)
    with session_scope(engine) as s:
        sync_employees(s, "t", client=_json(EMPLOYEES))
        for d in (D12, D13):
            sync_day_status(s, d, d, "t", client=_json(_status_rows(d)))
        apimode.save_config(s, {"mode": "on", **MAPPING}, "t")
        cfg = get_email_settings(s, settings)
        save_email_settings(s, cfg.model_copy(update={"mode": "test", "approval_required": True, "auto_send": True,
                                                      "wait_for_permission": True, "test_recipient": TEST_TO}), "t")
    return refetched


def _items(s, day: date, monthly: bool = False):
    q = s.query(MailItem).filter(MailItem.report_date == day)
    q = q.filter(MailItem.recipient_key.like("MONTHLY:%") if monthly else ~MailItem.recipient_key.like("MONTHLY:%"))
    return q.all()


def _row(s, day: date, code: str) -> EmployeeDay:
    up = m1.current_upload(s, day)
    return s.query(EmployeeDay).filter_by(upload_id=up.upload_id, employee_code=code).one()


def test_daily_job_builds_from_pocket_without_permission_and_waits_for_approval(settings, engine, ho):
    r = jobs.run_daily(settings, engine, D13)
    assert r["status"] == jobs.SUCCESS and r["refetch"] == "SUCCESS" and r["built_from_api"]
    assert ho == [(D13, D13)]                                    # yesterday re-fetched before it is built
    assert r["send_mode"] == m1.MANUAL                           # approval on: prepared, not sent
    with session_scope(engine) as s:
        items = _items(s, D13)
        assert items and all(i.status not in (mail.SENT, mail.SAVED, mail.TEST_SENT) for i in items)
        assert "LATE" in (_row(s, D13, "E2").flags or "")        # no permission yet


def test_month_end_waits_for_the_permission_report_then_runs_by_itself(settings, engine, ho, tmp_path):
    for d in (D12, D13):
        assert jobs.run_daily(settings, engine, d)["status"] == jobs.SUCCESS
    assert month_end.scheduled(settings, engine, "2026-11")["status"] == "WAITING"

    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "none"})})
    two_months = permission_file([("E2", "13/11/2026", "09:30", "11:30", "Approved"), ("E3", "01/12/2026", "14:00", "16:00", "Approved")])
    month = permission_file([("E2", "13/11/2026", "09:30", "11:30", "Approved"), ("E3", "12/11/2026", "15:30", "19:30", "Approved")])
    with TestClient(create_app(local, engine, frontend_dist=tmp_path / "none"), base_url="http://localhost") as c:
        bad = c.post("/api/v1/days/permission-month", headers=H, files={"file": ("PermissionReport.xlsx", two_months)})
        assert bad.status_code == 422 and "more than one month" in bad.json()["detail"]
        ok = c.post("/api/v1/days/permission-month", headers=H, files={"file": ("PermissionReport.xlsx", month)})
        assert ok.status_code == 202 and ok.json()["month"] == "2026-11"           # the month-end ran in the background
        st = c.get("/api/v1/days/permission-month").json()
    assert st["months"]["2026-11"]["run"]["status"] == jobs.SUCCESS and st["email"]["test_recipient"] == TEST_TO
    assert (date(2026, 11, 1), date(2026, 11, 30)) in ho                          # the whole month re-fetched first
    with session_scope(engine) as s:
        assert "LATE" not in (_row(s, D13, "E2").flags or "")                     # the approved permission excuses it
        assert m1.current_upload(s, D13).permission_path and m1.current_upload(s, D13).data_source == apimode.API
        monthly_items = _items(s, date(2026, 11, 30), monthly=True)
        assert monthly_items and all(i.status not in (mail.SENT, mail.SAVED, mail.TEST_SENT) for i in monthly_items)
        assert s.query(JobRun).filter_by(job="MONTH_END", target="2026-11", status=jobs.SUCCESS).count() == 1
    assert month_end.scheduled(settings, engine, "2026-11")["status"] == "DONE"


def test_unfinished_month_and_wrong_file_are_refused(settings, engine, ho):
    from tests.integration.test_daily import summary_file, CASES

    with session_scope(engine) as s:
        with pytest.raises(m1.FileError, match="not ended"):
            month_end.record_upload(s, settings, "p.xlsx", permission_file([("E2", "01/12/2026", "09:30", "11:30", "Approved")]), "t")
        with pytest.raises(m1.FileError, match="not a Permission Report"):
            month_end.record_upload(s, settings, "a.xlsx", summary_file(CASES), "t")


def test_after_approval_is_switched_off_emails_go_only_to_the_test_address(settings, engine, ho):
    with session_scope(engine) as s:
        cfg = get_email_settings(s, settings)
        save_email_settings(s, cfg.model_copy(update={"approval_required": False}), "t")
    r = jobs.run_daily(settings, engine, D12)
    assert r["status"] == jobs.SUCCESS and r["send_mode"] == m1.AUTO
    with session_scope(engine) as s:
        items = _items(s, D12)
        assert items and all(i.status in (mail.SAVED, mail.TEST_SENT) for i in items)   # test mode: outbox, test address
        assert all(i.status != mail.SENT for i in items)
