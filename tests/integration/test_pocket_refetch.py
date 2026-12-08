"""Re-fetching past days from Pocket HRMS: the daily catch-up of the scheduled sync, the shared helper, the API mode
endpoint and `main.py pocket-sync --from/--to`. Pocket HRMS is faked; no network."""

from __future__ import annotations

import argparse
from datetime import date

import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from database.connection import session_scope
from integrations.pockethrms.daysync import sync_day_status
from integrations.pockethrms.sync import sync_attendance, sync_employees
from tests.integration.test_workforce_platform import H, client, emp, ist


@pytest.fixture
def ranges(monkeypatch):
    """Fake Pocket HRMS for the scheduled sync and the helper; records every (kind, from, to) asked for."""
    seen: list[tuple[str, date, date]] = []

    def att(session, d_from, d_to, actor, **kw):
        seen.append(("attendance", d_from, d_to))
        return sync_attendance(session, d_from, d_to, actor, client=client(att_rows=[]))

    def day(session, d_from, d_to, actor, **kw):
        seen.append(("day_status", d_from, d_to))
        return sync_day_status(session, d_from, d_to, actor, client=client(att_rows=[]))

    import integrations.pockethrms.autosync as auto
    import integrations.pockethrms.refetch as refetch_mod
    monkeypatch.setattr(auto, "sync_employees", lambda s, actor, **kw: sync_employees(s, actor, client=client([emp("E001")])))
    for mod in (auto, refetch_mod):
        monkeypatch.setattr(mod, "sync_attendance", att)
        monkeypatch.setattr(mod, "sync_day_status", day)
    monkeypatch.setenv("POCKET_HRMS_AUTH_TOKEN", "unit-test-token")
    return seen


def test_scheduled_sync_catches_up_the_week_before_yesterday_once_a_day(settings, engine, ranges):
    from integrations.pockethrms.autosync import run_scheduled

    first = run_scheduled(settings, engine, now=ist(9))                 # 28-Nov-2026 09:05 IST
    assert first["attendance"] == "SUCCESS" and first["catch_up"] == "SUCCESS"
    assert ("attendance", date(2026, 11, 27), date(2026, 11, 28)) in ranges          # yesterday + today, as before
    assert ("attendance", date(2026, 11, 20), date(2026, 11, 26)) in ranges          # the 7 days before yesterday
    assert ("day_status", date(2026, 11, 20), date(2026, 11, 26)) in ranges
    again = run_scheduled(settings, engine, now=ist(10))
    assert again["attendance"] == "SUCCESS" and again["catch_up"].startswith("skipped")
    assert run_scheduled(settings, engine, now=ist(23))["catch_up"].startswith("skipped (outside")


def test_refetch_helper_answers_busy_not_configured_and_checks_the_range(settings, engine, ranges, monkeypatch):
    from daily.jobs import job_lock
    from integrations.pockethrms.autosync import LOCK_NAME
    from integrations.pockethrms.refetch import refetch

    d = date(2026, 12, 5)
    with session_scope(engine) as s:
        out = refetch(s, settings, d, d, "t")
    assert out["status"] == "SUCCESS" and ("attendance", d, d) in ranges and ("day_status", d, d) in ranges
    with job_lock(settings, LOCK_NAME), session_scope(engine) as s:
        assert refetch(s, settings, d, d, "t")["status"] == "BUSY"                    # never alongside another sync
    with session_scope(engine) as s, pytest.raises(ValueError):
        refetch(s, settings, d, date(2026, 12, 1), "t")
    with session_scope(engine) as s, pytest.raises(ValueError):
        refetch(s, settings, date(2026, 1, 1), d, "t")                                 # more than 93 days
    monkeypatch.delenv("POCKET_HRMS_AUTH_TOKEN")
    with session_scope(engine) as s:
        assert refetch(s, settings, d, d, "t")["status"] == "NOT_CONFIGURED"


def test_api_mode_refetch_endpoint(settings, engine, ranges):
    local = settings.model_copy(update={"auth": settings.auth.model_copy(update={"mode": "none"})})
    with TestClient(create_app(local, engine), base_url="http://localhost") as c:
        r = c.post("/api/v1/api-mode/refetch", headers=H, json={"day": "2026-12-05"})
    assert r.status_code == 200 and r.json()["status"] == "SUCCESS" and r.json()["from"] == "2026-12-05"
    assert ("day_status", date(2026, 12, 5), date(2026, 12, 5)) in ranges


def test_pocket_sync_command_refetches_a_range(settings, engine, monkeypatch, capsys):
    import main
    import integrations.pockethrms.refetch as refetch_mod

    asked = []

    def fake(session, s, d_from, d_to, actor):
        asked.append((d_from, d_to))
        return {"status": "SUCCESS", "from": d_from.isoformat(), "to": d_to.isoformat(), "attendance": "SUCCESS",
                "day_status": "SUCCESS", "records": 12, "error": None}

    monkeypatch.setattr(refetch_mod, "refetch", fake)
    monkeypatch.setattr(main, "_engine", lambda: engine)
    args = argparse.Namespace(date_from="2026-12-03", date_to="2026-12-05", employees=False, attendance=False)
    assert main.cmd_pocket_sync(args) == 0 and asked == [(date(2026, 12, 3), date(2026, 12, 5))]
    assert "re-fetch 2026-12-03 to 2026-12-05 | SUCCESS" in capsys.readouterr().out
    assert main.cmd_pocket_sync(argparse.Namespace(date_from="05-12-2026", date_to=None, employees=False, attendance=False)) == 2
