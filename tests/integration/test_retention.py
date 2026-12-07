"""Attendance retention (daily/retention.py): keep the last 90 days and nothing before keep_from; each older day is
archived, then removed only after a later backup. Synthetic data only."""

from __future__ import annotations

import json
import zipfile
from datetime import date, timedelta

from sqlalchemy import func, select

from daily import jobs, retention
from database.connection import session_scope
from database.models.daily import JobRun, PermissionDayStatus
from database.models.platform import RawRecord
from database.models.sales import SalesLocation
from database.models.staff import PocketAttendance
from ingestion import landing

TODAY = date(2026, 12, 7)
OLD_DAYS = ["2026-09-30", "2026-10-02", "2026-10-03", "2026-10-15"]


def _settings(settings, **kw):
    jobs_ = settings.jobs.model_copy(update={"attendance_keep_days": 90, "attendance_keep_from": date(2026, 11, 1),
                                             "attendance_retention_auto": False, **kw})
    return settings.model_copy(update={"jobs": jobs_})


def _seed(engine):
    with session_scope(engine) as s:
        for d in (date(2026, 9, 30), date(2026, 10, 15), date(2026, 11, 1), date(2026, 12, 5)):
            s.add(PocketAttendance(employee_code="E1", attendance_date=d, punch_state="BOTH"))
        s.add(SalesLocation(code="S1", day=date(2026, 10, 2), kind="ATT", lat=28.6, lng=77.2, source="DAY"))
        s.add(PermissionDayStatus(report_date=date(2026, 10, 3), complete=True, updated_by="hr"))


def _backup(engine):
    with session_scope(engine) as s:
        run = jobs.start_job(s, "BACKUP", "x", "CLI", "t")
        jobs.finish_job(s, run, jobs.SUCCESS, {})


def test_cutoff_is_ninety_days_and_never_before_keep_from(settings):
    st = _settings(settings)
    assert retention.cutoff(st, TODAY) == date(2026, 11, 1)                # 9 Sep by days; the floor wins
    assert retention.cutoff(st, date(2027, 3, 15)) == date(2026, 12, 16)   # 16 Dec .. 15 Mar = 90 days
    assert retention.cutoff(st, date(2027, 3, 16)) == date(2026, 12, 17)   # one day later, one more day goes
    assert retention.cutoff(st, date(2027, 1, 29)) == date(2026, 11, 1)


def test_each_old_day_is_archived_then_deleted_only_after_a_later_backup(settings, engine):
    st = _settings(settings)
    _seed(engine)
    with session_scope(engine) as s:
        landing.land_sync(s, "ATTENDANCE", "t", [("E1|2026-10-15", {"x": 1})], 1)
        s.flush()
        for r in s.scalars(select(RawRecord)):
            r.last_seen_at = r.last_seen_at - timedelta(days=90)

    preview = retention.run(st, engine, confirm=False, trigger="CLI", actor="t", today=TODAY)
    assert preview["status"] == "PREVIEW" and preview["keep_from"] == "2026-11-01"
    assert [(m["day"], m["action"], m["rows"]) for m in preview["days"]] == [(d, "ARCHIVE", 1) for d in OLD_DAYS]
    with session_scope(engine) as s:
        assert s.scalar(select(func.count()).select_from(PocketAttendance)) == 4     # a preview changes nothing

    first = retention.run(st, engine, confirm=True, trigger="CLI", actor="t", today=TODAY)
    assert [m["action"] for m in first["days"]] == ["ARCHIVED"] * 4 and first["raw_deleted"] == 0
    with zipfile.ZipFile(first["days"][3]["archive"]) as z:
        manifest = json.loads(z.read("manifest.json"))
        assert manifest["day"] == "2026-10-15" and manifest["counts"]["pocket_attendance"] == 1
        assert manifest["counts"]["sales_location"] == 0
        assert json.loads(z.read("pocket_attendance.jsonl").decode().splitlines()[0])["attendance_date"] == "2026-10-15"

    again = retention.run(st, engine, confirm=True, trigger="CLI", actor="t", today=TODAY)
    assert {m["action"] for m in again["days"]} == {"WAIT_BACKUP"}          # no backup after the archive yet

    _backup(engine)
    done = retention.run(st, engine, confirm=True, trigger="CLI", actor="t", today=TODAY)
    assert [m["action"] for m in done["days"]] == ["DELETED"] * 4 and done["raw_deleted"] == 1
    with session_scope(engine) as s:
        kept = sorted(s.scalars(select(PocketAttendance.attendance_date)))
        assert kept == [date(2026, 11, 1), date(2026, 12, 5)]
        assert s.scalar(select(func.count()).select_from(SalesLocation)) == 0
        assert s.scalar(select(func.count()).select_from(PermissionDayStatus)) == 0
        assert {r.job for r in s.scalars(select(JobRun))} >= {"ATT_ARCHIVE", "ATT_DELETE"}
    assert retention.run(st, engine, confirm=False, trigger="CLI", actor="t", today=TODAY)["days"] == []


def test_the_window_moves_one_day_each_night(settings, engine):
    """Night after night the oldest day falls out: archived one night, removed the next."""
    st = _settings(settings, attendance_keep_from=None)
    with session_scope(engine) as s:
        for d in (date(2026, 12, 15), date(2026, 12, 16), date(2026, 12, 17)):
            s.add(PocketAttendance(employee_code="E1", attendance_date=d, punch_state="BOTH"))
    night1 = retention.run(st, engine, confirm=True, trigger="SCHEDULED", actor="t", today=date(2027, 3, 15))
    assert [(m["day"], m["action"]) for m in night1["days"]] == [("2026-12-15", "ARCHIVED")]
    _backup(engine)
    night2 = retention.run(st, engine, confirm=True, trigger="SCHEDULED", actor="t", today=date(2027, 3, 16))
    assert [(m["day"], m["action"]) for m in night2["days"]] == [("2026-12-15", "DELETED"), ("2026-12-16", "ARCHIVED")]
    with session_scope(engine) as s:
        assert sorted(s.scalars(select(PocketAttendance.attendance_date))) == [date(2026, 12, 16), date(2026, 12, 17)]


def test_rows_added_after_the_archive_are_archived_again(settings, engine):
    st = _settings(settings)
    _seed(engine)
    retention.run(st, engine, confirm=True, trigger="CLI", actor="t", today=TODAY)
    _backup(engine)
    with session_scope(engine) as s:                      # a late sync brings back an archived day
        s.add(PocketAttendance(employee_code="E2", attendance_date=date(2026, 10, 15), punch_state="BOTH"))
    out = retention.run(st, engine, confirm=True, trigger="CLI", actor="t", today=TODAY)
    by = {m["day"]: m["action"] for m in out["days"]}
    assert by == {"2026-09-30": "DELETED", "2026-10-02": "DELETED", "2026-10-03": "DELETED",
                  "2026-10-15": "ARCHIVED"}
    with session_scope(engine) as s:
        assert s.scalar(select(func.count()).select_from(PocketAttendance)
                        .where(PocketAttendance.attendance_date < date(2026, 11, 1))) == 2


def test_auto_acts_only_when_switched_on(settings, engine, monkeypatch, capsys):
    import main

    _seed(engine)
    monkeypatch.setattr(main, "get_settings", lambda: _settings(settings))
    monkeypatch.setattr(main, "_engine", lambda: engine)
    assert main.main(["attendance-retention", "--auto"]) == 0
    assert "off" in capsys.readouterr().out
    with session_scope(engine) as s:
        assert s.scalar(select(func.count()).select_from(PocketAttendance)) == 4
    monkeypatch.setattr(main, "get_settings", lambda: _settings(settings, attendance_retention_auto=True))
    assert main.main(["attendance-retention", "--auto"]) == 0
    assert "ARCHIVED" in capsys.readouterr().out


def test_production_settings_switch_the_nightly_removal_on(settings):
    from core.config import load_settings

    s = load_settings()
    assert s.jobs.attendance_keep_days == 90 and s.jobs.attendance_retention_auto is True
    assert s.jobs.attendance_keep_from == date(2026, 12, 1)
