"""Attendance retention: keep the last jobs.attendance_keep_days days (today included), and nothing before
jobs.attendance_keep_from. Every night the day that falls out of the window is archived, then removed.
Covers all attendance data:

    Module 1      attendance.employee_day (via its day upload), permission_entry, permission_day_status,
                  and the stored upload files of those days
    Pocket HRMS   attendance.pocket_attendance, attendance.pocket_day_status
    Field Sales   sales.sales_employee_day (via its day upload), sales_call, sales_location, sales_device, sales_case,
                  sales_day_score, sales_history_day, sales_photo and their photo pairs
    raw landing   ingest.raw_record of those sources last seen before the cut-off

A day is never removed straight away. Per day, older than the cut-off:
  1. ARCHIVE: every row of the day goes into storage/archive/attendance/attendance_<day>_<stamp>.zip (one JSON
     lines file per table, plus manifest.json with the counts); its SHA-256 and counts are recorded (job ATT_ARCHIVE).
  2. DELETE, on a later run, only when the archive file still matches its SHA-256, the day's row counts still equal
     the archive's (else it is archived again), and a database backup finished AFTER the archive was written.
The nightly backup task runs this after every backup, so a day is archived one night and removed the next.
Upload days' records (day_upload, sales_day_upload), mail logs and monthly summaries are kept: they are small and
other records point at them.

    plan(...)  what would happen (read-only);   run(..., confirm=True)  archive / delete as the plan says
The 23:30 backup task runs `main.py attendance-retention --auto` after each backup: it acts only when
jobs.attendance_retention_auto is on (it is, in config/settings.yaml).
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from core.config import Settings
from core.timeutils import now_utc, today_ist
from daily import jobs
from database.connection import session_scope
from database.models.daily import DayUpload, EmployeeDay, JobRun, PermissionDayStatus, PermissionEntry
from database.models.platform import RawRecord
from database.models.sales import (SalesCall, SalesCase, SalesDayScore, SalesDayUpload, SalesDevice, SalesEmployeeDay,
                                   SalesHistoryDay, SalesLocation, SalesPhoto, SalesPhotoPair)
from database.models.staff import PocketAttendance, PocketDayStatus
from ingestion.landing import jsonable

ARCHIVE_JOB, DELETE_JOB = "ATT_ARCHIVE", "ATT_DELETE"
RAW_SOURCES = ("POCKET_ATTENDANCE", "POCKET_DAY_STATUS", "M1_FILES", "M1_PERMISSION_ENTRY", "BIZOM_FILES",
               "BIZOM_HISTORY")


@dataclass(frozen=True)
class Part:
    name: str              # module label
    model: type
    day_col: object | None = None       # the row's own date column
    via: tuple | None = None            # (upload model, its date column): rows found through their day upload


PARTS: tuple[Part, ...] = (
    Part("Module 1", EmployeeDay, via=(DayUpload, DayUpload.report_date)),
    Part("Module 1", PermissionEntry, PermissionEntry.report_date),
    Part("Module 1", PermissionDayStatus, PermissionDayStatus.report_date),
    Part("Pocket HRMS", PocketAttendance, PocketAttendance.attendance_date),
    Part("Pocket HRMS", PocketDayStatus, PocketDayStatus.attendance_date),
    Part("Field Sales", SalesEmployeeDay, via=(SalesDayUpload, SalesDayUpload.report_date)),
    Part("Field Sales", SalesCall, SalesCall.day),
    Part("Field Sales", SalesLocation, SalesLocation.day),
    Part("Field Sales", SalesDevice, SalesDevice.day),
    Part("Field Sales", SalesCase, SalesCase.day),
    Part("Field Sales", SalesDayScore, SalesDayScore.day),
    Part("Field Sales", SalesHistoryDay, SalesHistoryDay.day),
    Part("Field Sales", SalesPhoto, SalesPhoto.day),
)


def cutoff(settings: Settings, today: date | None = None) -> date:
    """The first day that is kept: (attendance_keep_days - 1) days before today, never before keep_from."""
    t = today or today_ist()
    first = t - timedelta(days=settings.jobs.attendance_keep_days - 1)
    floor = settings.jobs.attendance_keep_from
    return max(first, floor) if floor else first


def _where(part: Part, start: date, end: date):
    if part.via is not None:
        upload, col = part.via
        ids = select(upload.upload_id).where(col >= start, col <= end)
        return part.model.upload_id.in_(ids)
    return part.day_col.between(start, end)


def _pairs_where(start: date, end: date):
    ids = select(SalesPhoto.id).where(SalesPhoto.day.between(start, end))
    return SalesPhotoPair.a_id.in_(ids) | SalesPhotoPair.b_id.in_(ids)


def _bounds(day: str) -> tuple[date, date]:
    d = date.fromisoformat(day)
    return d, d


def counts(session: Session, day: str) -> dict[str, int]:
    start, end = _bounds(day)
    out = {p.model.__tablename__: session.scalar(select(func.count()).select_from(p.model).where(_where(p, start, end)))
           or 0 for p in PARTS}
    out[SalesPhotoPair.__tablename__] = session.scalar(select(func.count()).select_from(SalesPhotoPair)
                                                       .where(_pairs_where(start, end))) or 0
    return out


def days_before(session: Session, cut: date) -> list[str]:
    """The days (YYYY-MM-DD) before the cut-off that still have attendance rows, oldest first."""
    found: set[date] = set()
    for p in PARTS:
        col = p.via[1] if p.via is not None else p.day_col
        q = select(col).where(col < cut).distinct()
        if p.via is not None:
            q = q.where(p.via[0].upload_id.in_(select(p.model.upload_id)))
        for d in session.scalars(q):
            if isinstance(d, str):
                d = date.fromisoformat(d[:10])
            if d is not None:
                found.add(d)
    return [d.isoformat() for d in sorted(found)]


def _latest(session: Session, job: str, day: str) -> JobRun | None:
    return session.scalar(select(JobRun).where(JobRun.job == job, JobRun.target == day, JobRun.status == jobs.SUCCESS)
                          .order_by(JobRun.id.desc()).limit(1))


def _aware(ts: datetime | None) -> datetime | None:
    return ts.replace(tzinfo=timezone.utc) if ts is not None and ts.tzinfo is None else ts


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def day_state(session: Session, day: str) -> dict:
    """What the day needs next: NOTHING (no rows), ARCHIVE, WAIT_BACKUP or DELETE, with the reason."""
    now = counts(session, day)
    total = sum(now.values())
    if total == 0:
        return {"day": day, "rows": 0, "counts": now, "action": "NOTHING", "why": "no attendance rows"}
    arch = _latest(session, ARCHIVE_JOB, day)
    info = json.loads(arch.summary) if arch and arch.summary else None
    base = {"day": day, "rows": total, "counts": now}
    if info is None:
        return {**base, "action": "ARCHIVE", "why": "not archived yet"}
    path = Path(info["path"])
    if not path.is_file() or _sha(path) != info["sha256"]:
        return {**base, "action": "ARCHIVE", "why": "the archive file is missing or has changed"}
    if info["counts"] != now:
        return {**base, "action": "ARCHIVE", "why": "rows changed since the archive was written"}
    backup = jobs.last_good_backup(session)
    if backup is None or backup.finished_at is None or _aware(backup.finished_at) <= _aware(arch.finished_at):
        return {**base, "action": "WAIT_BACKUP", "why": "no successful backup since the archive was written",
                "archive": str(path)}
    return {**base, "action": "DELETE", "why": "archived and backed up", "archive": str(path)}


def plan(settings: Settings, engine, today: date | None = None) -> dict:
    cut = cutoff(settings, today)
    with session_scope(engine) as s:
        days = [day_state(s, m) for m in days_before(s, cut)]
        raw = s.scalar(select(func.count()).select_from(RawRecord).where(RawRecord.source.in_(RAW_SOURCES),
                                                                           RawRecord.last_seen_at < _start_utc(cut))) or 0
    return {"keep_from": cut.isoformat(), "keep_days": settings.jobs.attendance_keep_days, "days": days,
            "raw_rows": raw}


def _start_utc(d: date) -> datetime:
    from core.timeutils import IST
    return datetime.combine(d, datetime.min.time(), tzinfo=IST).astimezone(timezone.utc)


def _archive(settings: Settings, session: Session, day: str) -> dict:
    start, end = _bounds(day)
    folder = settings.storage.area("archive") / "attendance"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"attendance_{day}_{datetime.now():%Y%m%d_%H%M%S}.zip"
    found: dict[str, int] = {}
    tmp = path.with_suffix(".part")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as z:
        targets = [(p.model, _where(p, start, end)) for p in PARTS] + [(SalesPhotoPair, _pairs_where(start, end))]
        for model, cond in targets:
            t = model.__table__
            buf = io.StringIO()
            n = 0
            for row in session.execute(select(t).where(cond).order_by(*t.primary_key.columns)).mappings():
                buf.write(json.dumps(jsonable(dict(row)), ensure_ascii=False, default=str) + "\n")
                n += 1
            found[t.name] = n
            z.writestr(f"{t.name}.jsonl", buf.getvalue())
        z.writestr("manifest.json", json.dumps({"day": day, "counts": found, "written_at": now_utc().isoformat()},
                                               indent=2))
    tmp.replace(path)
    with zipfile.ZipFile(path) as z:                     # read it back: every table's line count must match
        for name, n in found.items():
            lines = z.read(f"{name}.jsonl").decode("utf-8").count("\n")
            if lines != n:
                raise RuntimeError(f"archive check failed for {name}: {lines} lines, {n} rows")
    return {"path": str(path), "sha256": _sha(path), "counts": found}


def _delete(settings: Settings, session: Session, day: str) -> dict:
    start, end = _bounds(day)
    out: dict[str, int] = {}
    out[SalesPhotoPair.__tablename__] = session.execute(delete(SalesPhotoPair).where(_pairs_where(start, end))).rowcount
    for p in PARTS:
        out[p.model.__tablename__] = session.execute(delete(p.model).where(_where(p, start, end))
                                                     .execution_options(synchronize_session=False)).rowcount
    session.execute(update(DayUpload).where(DayUpload.report_date.between(start, end))
                    .values(stored_path=None, permission_path=None, bizom_path=None, onduty_path=None))
    return out


def _remove_upload_folders(settings: Settings, day: str) -> int:
    import shutil

    start, end = _bounds(day)
    root = settings.storage.area("uploads")
    removed = 0
    if root.is_dir():
        for folder in root.iterdir():
            try:
                d = date.fromisoformat(folder.name)
            except ValueError:
                continue
            if start <= d <= end and folder.is_dir():
                shutil.rmtree(folder)
                removed += 1
    return removed


def run(settings: Settings, engine, *, confirm: bool, trigger: str, actor: str, today: date | None = None) -> dict:
    """Without confirm: the plan. With confirm: archive the days that need it, delete the days that are ready,
    and remove raw versions of attendance sources last seen before the cut-off once no older day is left."""
    if not confirm:
        return {"status": "PREVIEW", **plan(settings, engine, today)}
    done: list[dict] = []
    with jobs.job_lock(settings, "cleanup"):
        p = plan(settings, engine, today)
        for m in p["days"]:
            if m["action"] == "ARCHIVE":
                with session_scope(engine) as s:
                    run_ = jobs.start_job(s, ARCHIVE_JOB, m["day"], trigger, actor)
                    rid = run_.id
                try:
                    with session_scope(engine) as s:
                        info = _archive(settings, s, m["day"])
                    with session_scope(engine) as s:
                        jobs.finish_job(s, s.get(JobRun, rid), jobs.SUCCESS, info)
                    done.append({"day": m["day"], "action": "ARCHIVED", "rows": m["rows"], "archive": info["path"]})
                except Exception as exc:          # noqa: BLE001 - recorded; nothing was deleted
                    with session_scope(engine) as s:
                        jobs.finish_job(s, s.get(JobRun, rid), jobs.FAILED, error=f"{type(exc).__name__}: {exc}")
                    done.append({"day": m["day"], "action": "ARCHIVE_FAILED", "error": str(exc)[:200]})
            elif m["action"] == "DELETE":
                with session_scope(engine) as s:
                    rid = jobs.start_job(s, DELETE_JOB, m["day"], trigger, actor).id
                with session_scope(engine) as s:
                    if day_state(s, m["day"])["action"] != "DELETE":      # re-checked inside the delete itself
                        jobs.finish_job(s, s.get(JobRun, rid), jobs.SKIPPED, {"why": "changed since the plan"})
                        continue
                    deleted = _delete(settings, s, m["day"])
                folders = _remove_upload_folders(settings, m["day"])     # files only after the commit
                result = {"deleted": deleted, "upload_folders_removed": folders, "archive": m.get("archive")}
                with session_scope(engine) as s:
                    jobs.finish_job(s, s.get(JobRun, rid), jobs.SUCCESS, result)
                done.append({"day": m["day"], "action": "DELETED", "rows": sum(deleted.values()), **result})
            else:
                done.append({"day": m["day"], "action": m["action"], "why": m["why"]})
        raw = 0
        with session_scope(engine) as s:
            if not days_before(s, date.fromisoformat(p["keep_from"])):     # no older attendance day left
                raw = s.execute(delete(RawRecord).where(RawRecord.source.in_(RAW_SOURCES),
                                                        RawRecord.last_seen_at < _start_utc(date.fromisoformat(p["keep_from"])))).rowcount
    return {"status": "DONE", "keep_from": p["keep_from"], "days": done, "raw_deleted": raw}
