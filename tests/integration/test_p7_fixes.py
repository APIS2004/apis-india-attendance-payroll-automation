"""Phase P7a fixes: cleanup (CQ-03), month-end guard (CQ-13), bootstrap leftovers (NEW-02), Module 2 settings
permission (SEC-04) and Bizom file inspection (SEC-06). Synthetic data only."""

from __future__ import annotations

import io
import zipfile
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from api.main import CSRF_HEADER, create_app
from command_centre import service as cc
from daily import jobs, monthly, service
from database.connection import session_scope
from database.models.daily import DayUpload, EmployeeDay, JobRun
from database.models.security import AppUser
from monitoring import ops
from sales import bizom
from security import bootstrap
from tests.integration.test_jobs import DAY, _month_of_uploads, master  # noqa: F401 (fixture)

H = {CSRF_HEADER: "1"}


# ---------------------------------------------------------------- CQ-03
def test_cleanup_removes_superseded_rows_all_paths_and_recalculate_says_why(engine, settings, master):  # noqa: F811
    settings = settings.model_copy(update={"jobs": settings.jobs.model_copy(update={"keep_months": 2})})  # the guard, not the window
    _month_of_uploads(engine, settings, days=1)
    with session_scope(engine) as s:
        service.recalculate(s, settings, DAY, "tester")                     # leaves a superseded upload behind
        assert s.query(DayUpload).filter_by(report_date=DAY).count() == 2
    monthly.generate(settings, engine, "2026-11", mode="manual")
    jobs.backup(settings, engine)
    done = monthly.cleanup(settings, engine, "2026-11", confirm=True, today=date(2027, 1, 5))
    assert done["status"] == jobs.SUCCESS
    with session_scope(engine) as s:
        assert s.query(EmployeeDay).count() == 0                            # superseded rows too
        for up in s.query(DayUpload):
            assert (up.stored_path, up.permission_path, up.bizom_path, up.onduty_path) == (None, None, None, None)
        with pytest.raises(service.StoredFilesGone, match="no longer stored"):
            service.recalculate(s, settings, DAY, "tester")
    assert not (settings.storage.area("uploads") / DAY.isoformat()).exists()
    with TestClient(create_app(settings, engine, frontend_dist=settings.storage.area("x"))) as api:
        r = api.post(f"/api/v1/days/{DAY.isoformat()}/recalculate", headers=H)
        assert r.status_code == 409 and "Upload the files again" in r.json()["detail"]


# ---------------------------------------------------------------- CQ-13
def test_scheduled_month_end_runs_once_manual_always(isolated_env, capsys, monkeypatch):
    import main
    from daily import monthly as m1_monthly
    from database.models.sales import SalesJobRun
    from sales import monthly as m2_monthly

    main.main(["init-db"])
    month = m1_monthly.previous_month()
    with session_scope(main._engine()) as s:
        s.add(JobRun(job="MONTHLY", target=month, trigger="SCHEDULED", status="SUCCESS", started_by="t"))
        s.add(SalesJobRun(job="MONTHLY", target=m2_monthly.previous_month(), trigger="SCHEDULED", status="SUCCESS", started_by="t"))
    called = []
    monkeypatch.setattr(m1_monthly, "generate", lambda *a, **k: called.append("m1") or {"month": month, "status": "SUCCESS"})
    monkeypatch.setattr(m2_monthly, "generate", lambda *a, **k: called.append("m2") or {"month": month, "status": "SUCCESS"})
    assert main.main(["monthly"]) == 0 and main.main(["sales-monthly"]) == 0
    assert called == [] and capsys.readouterr().out.count("already generated - skipped") == 2
    main.main(["monthly", "--manual"])
    main.main(["sales-monthly", "--month", month])
    assert called == ["m1", "m2"]


# ---------------------------------------------------------------- NEW-02
def test_bootstrap_leftovers_are_reported(engine, settings):
    env = {bootstrap.PASSWORD_ENV: "root"}
    with session_scope(engine) as s:
        assert bootstrap.leftover(s, env) == []                             # no users yet: the variable is needed
        assert bootstrap.ensure_bootstrap_admin(s, env) == "root"
        left = bootstrap.leftover(s, env)
        assert len(left) == 2 and "remove it" in left[0] and "root" in left[1] and "root" not in left[0].split("set")[0]
        s.scalar(select(AppUser).where(AppUser.username == "root")).must_change_password = False
        assert len(bootstrap.leftover(s, env)) == 1 and bootstrap.leftover(s, {}) == []


def test_bootstrap_leftover_in_monitor_and_command_centre(engine, monkeypatch):
    monkeypatch.setenv(bootstrap.PASSWORD_ENV, "root")
    with session_scope(engine) as s:
        bootstrap.ensure_bootstrap_admin(s)
    assert ops.check_bootstrap(engine).status is ops.Status.WARN
    with session_scope(engine) as s:
        item = {i["key"]: i for i in cc.summary(s, token_configured=False)["attention"]}["security_bootstrap"]
    assert item["count"] == 2 and item["link"] == "/users" and "root" not in item["title"]
    monkeypatch.delenv(bootstrap.PASSWORD_ENV)
    with session_scope(engine) as s:
        s.scalar(select(AppUser)).must_change_password = False
    assert ops.check_bootstrap(engine).status is ops.Status.OK


# ---------------------------------------------------------------- SEC-04
def test_sales_settings_need_manage_settings(engine, settings, tmp_path):
    from security.authentication import hash_password
    from database.repositories.security_repository import SecurityRepository

    with session_scope(engine) as s:
        SecurityRepository(s).create_user("viewer.one", "Viewer", hash_password("Viewer-Pass-2026!"), ["VIEWER"], created_by="t")
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "local"})})
    with TestClient(create_app(local, engine, frontend_dist=tmp_path / "x"), base_url="http://localhost") as c:
        assert c.post("/api/v1/auth/login", headers=H, json={"username": "viewer.one", "password": "Viewer-Pass-2026!"}).status_code == 200
        assert c.get("/api/v1/sales/settings").status_code == 403
        assert c.get("/api/v1/sales/days").status_code == 200                # read access unchanged


# ---------------------------------------------------------------- SEC-06
def _xlsx_with(extra: str | None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", "<workbook/>")
        if extra:
            z.writestr(extra, b"x")
    return buf.getvalue()


@pytest.mark.parametrize("name,data,why", [
    ("a.xlsx", _xlsx_with("xl/vbaProject.bin"), "macros"),
    ("a.xlsx", bytes.fromhex("D0CF11E0A1B11AE1") + b"0" * 64, "password-protected"),
    ("a.xlsm", _xlsx_with(None), "Macro-enabled"),
    ("a.csv", b"PK\x03\x04binary", "binary"),
    ("a.csv", b"", "empty"),
    ("a.zip", b"PK\x03\x04", "Archive"),
])
def test_bizom_files_get_the_same_inspection_as_module_1(name, data, why):
    with pytest.raises(bizom.BizomError, match=why):
        bizom.read_rows(data, name)


def test_bizom_csv_row_limit(monkeypatch):
    import ingestion.file_reader as fr
    monkeypatch.setattr(fr, "MAX_ROWS", 3)
    with pytest.raises(bizom.BizomError, match="more than 3 rows"):
        bizom.read_rows(b"a\n1\n2\n3\n4\n", "x.csv")


# ---------------------------------------------------------------- SEC-03
def test_device_key_warning(settings):
    from pydantic import SecretStr
    no_key = settings.model_copy(update={"api": settings.api.model_copy(update={"secret_key": None})})
    with_key = settings.model_copy(update={"api": settings.api.model_copy(update={"secret_key": SecretStr("k" * 32)})})
    assert ops.check_device_key(no_key).status is ops.Status.WARN
    assert ops.check_device_key(with_key).status is ops.Status.OK


# ---------------------------------------------------------------- CQ-01 / CQ-04
def test_sent_email_records_survive_a_later_failure(engine, settings):
    from sales import mail as m2mail
    from sales import service as m2
    from tests.integration.test_sales import STAFF, STAFF_HEAD, attendance_csv, calls_csv, eod_csv
    from sales import staff as m2staff

    with session_scope(engine) as s:
        m2staff.import_rows(s, [STAFF_HEAD] + STAFF, "tester", "test")
        up = m2.process(s, [("a.csv", attendance_csv()), ("e.csv", eod_csv()), ("c.csv", calls_csv())], "tester")
        day = up.report_date
    with pytest.raises(RuntimeError):
        with session_scope(engine) as s:
            items = [i for i in m2mail.items_for(s, day) if i.status == m2mail.PENDING]
            assert m2mail.send_items(s, items, "tester", settings.storage.area("sales_outbox"))
            raise RuntimeError("a later step fails")                     # used to roll the send records back
    with session_scope(engine) as s:
        assert {i.status for i in m2mail.items_for(s, day) if i.recipient_key != "DIRECTOR"} >= {"SAVED"}
        assert not [i for i in m2mail.items_for(s, day) if i.status == m2mail.PENDING]


def _m1_items(s, settings):
    from daily import mail as m1mail
    from daily import service as m1
    from tests.integration.test_daily import CASES, summary_file
    m1.process_files(s, settings, [("AttendanceSummary.xlsx", summary_file(CASES))], "tester")
    up = m1.current_upload(s, date(2026, 11, 13))
    m1mail.build_plan(s, settings, up, "tester")
    return [i for i in m1mail.items_for(s, up.report_date) if i.status in (m1mail.PENDING, m1mail.FAILED)]


@pytest.mark.parametrize("maybe_sent,attempts,note", [(True, 1, "check the Sent folder"), (False, 3, "Could not reach")])
def test_possibly_delivered_email_is_not_retried(engine, settings, monkeypatch, maybe_sent, attempts, note):
    from daily import mail as m1mail
    from daily.mailer import MailError

    monkeypatch.setattr(m1mail, "SLEEP", lambda _s: None)
    calls = []

    def failing(cfg, message, outbox):
        calls.append(1)
        raise MailError("No answer from Gmail: ReadTimeout" if maybe_sent else "Could not reach Gmail: ConnectError", maybe_sent=maybe_sent)

    monkeypatch.setattr(m1mail, "send", failing)
    with session_scope(engine) as s:
        items = _m1_items(s, settings)[:1]
        assert items
        cfg = m1mail.get_email_settings(s, settings)
        done = m1mail.send_items(s, settings, items, "tester")
    assert len(calls) == (1 if maybe_sent else cfg.retry_attempts) and done[0].status == m1mail.FAILED and note in done[0].note


def test_gmail_token_is_reused_and_errors_are_classified(monkeypatch, tmp_path):
    import httpx
    from core.config import EmailSettings
    from daily import mailer

    calls = []

    def fake(method, url, **kw):
        calls.append(url)
        if "token" in url:
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if len(calls) == 4:
            raise httpx.ReadTimeout("slow")
        if len(calls) == 5:
            raise httpx.ConnectError("down")
        return httpx.Response(200, json={"id": "m"})

    monkeypatch.setattr(httpx, "request", fake)
    for k in mailer.GMAIL_SECRETS:
        monkeypatch.setenv(k, "x")
    cfg = EmailSettings(mode="live", sender="attendance@example.com")
    msg = mailer.build_message("attendance@example.com", ["a@example.com"], "S", "<p>x</p>", "x", [])
    mailer.send(cfg, msg, tmp_path)
    mailer.send(cfg, msg, tmp_path)
    assert calls.count("https://oauth2.googleapis.com/token") == 1                   # one token for both emails
    with pytest.raises(mailer.MailError) as timeout:
        mailer.send(cfg, msg, tmp_path)
    assert timeout.value.maybe_sent is True
    with pytest.raises(mailer.MailError) as down:
        mailer.send(cfg, msg, tmp_path)
    assert down.value.maybe_sent is False
