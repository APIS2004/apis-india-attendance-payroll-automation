"""Operational monitoring for ``main.py monitor`` (DevOps phase D; docs/devops/MONITORING_GUIDE.md).

Each check returns OK / WARN / FAIL with a short, non-personal detail: no names, emails, GPS or credentials are ever
put in a result. ``run`` executes them all; with ``alert=True`` HR-IT is emailed through the application's existing
job-alert path when something is not OK - at most once per distinct problem set every ``REALERT_HOURS`` hours.
"""

from __future__ import annotations

import ipaddress
import json
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from sqlalchemy import Engine, func, select

from core.config import Settings
from core.timeutils import IST, ensure_utc, now_utc
from monitoring.health import Status

BACKUP_MAX_AGE_HOURS = 26          # nightly backup at 23:30 + slack
JOB_LOOKBACK_HOURS = 26
DISK_MIN_FREE_GB = 5.0
DISK_MIN_FREE_PCT = 10.0
FAILED_LOGINS_WARN = 10            # per 24 h
LOG_ERRORS_WARN = 5                # ERROR lines in the last 24 h
LOG_TAIL_BYTES = 5 * 1024 * 1024
REALERT_HOURS = 6


@dataclass(frozen=True)
class Result:
    name: str
    status: Status
    detail: str


def _bind_all(host: str) -> bool:
    """A bind-all address (0.0.0.0 / ::) is not a place to connect to; such a server is checked through loopback."""
    try:
        return ipaddress.ip_address(host).is_unspecified
    except ValueError:
        return False


def check_web(settings: Settings, url: str | None = None, timeout: float = 5.0) -> Result:
    """The running web app answers /api/health with status ok (HTTP 503 = database not ready)."""
    host = "127.0.0.1" if _bind_all(settings.api.host) else settings.api.host
    url = url or f"http://{host}:{settings.api.port}/api/health"
    try:
        r = httpx.get(url, timeout=timeout)
    except httpx.HTTPError as exc:
        return Result("Web app", Status.FAIL, f"no answer from {url} ({type(exc).__name__})")
    try:
        body = r.json()
    except ValueError:
        body = {}
    ms = round(r.elapsed.total_seconds() * 1000)
    if r.status_code == 200 and body.get("status") == "ok":
        version = f", version {body['version']}" if body.get("version") else ""
        return Result("Web app", Status.WARN if ms > 2000 else Status.OK, f"healthy in {ms} ms{version}")
    return Result("Web app", Status.FAIL, f"HTTP {r.status_code}, status {body.get('status', '?')}")


def check_database(engine: Engine, settings: Settings) -> Result:
    from database.connection import check_database as _check
    from database.migrate import head_revision

    db = _check(engine, settings)
    if not db.reachable:
        return Result("Database", Status.FAIL, db.detail)
    head = head_revision()
    if db.schema_revision != head:
        return Result("Database", Status.FAIL, f"schema {db.schema_revision or 'none'}, expected {head}")
    return Result("Database", Status.OK, f"{db.backend}, schema {db.schema_revision}")


def check_backup(engine: Engine, settings: Settings) -> Result:
    if settings.database.backend != "sqlite":
        return Result("Backup", Status.OK, "SQL Server: backed up with its own tools (not checked here)")
    from database.connection import session_scope
    from database.models.daily import JobRun

    with session_scope(engine) as s:
        last = s.scalar(select(JobRun).where(JobRun.job == "BACKUP", JobRun.status == "SUCCESS").order_by(JobRun.id.desc()))
        finished = ensure_utc(last.finished_at) if last else None
        summary = json.loads(last.summary) if last and last.summary else {}
    if finished is None:
        return Result("Backup", Status.FAIL, "no successful database backup recorded")
    age = (now_utc() - finished).total_seconds() / 3600
    file = Path(summary.get("file") or "")
    if not file.is_file() or file.stat().st_size == 0:
        return Result("Backup", Status.FAIL, f"last backup file is missing ({file.name or '?'})")
    if age > BACKUP_MAX_AGE_HOURS:
        return Result("Backup", Status.FAIL, f"last successful backup is {age:.0f} h old")
    return Result("Backup", Status.OK, f"{file.name}, {age:.1f} h old")


def check_disk(settings: Settings) -> Result:
    path = settings.storage.base_dir
    path.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(path)
    free_gb, pct = usage.free / 1024 ** 3, 100 * usage.free / usage.total
    detail = f"{free_gb:.1f} GB free ({pct:.0f} %) on the data drive"
    if free_gb < DISK_MIN_FREE_GB / 2 or pct < DISK_MIN_FREE_PCT / 2:
        return Result("Disk", Status.FAIL, detail)
    if free_gb < DISK_MIN_FREE_GB or pct < DISK_MIN_FREE_PCT:
        return Result("Disk", Status.WARN, detail)
    return Result("Disk", Status.OK, detail)


def check_jobs(engine: Engine) -> Result:
    """The latest run of each scheduled job in the last 26 h (both modules): FAILED / stuck RUNNING is reported."""
    from database.connection import session_scope
    from database.models.daily import JobRun
    from database.models.sales import SalesJobRun

    since = now_utc() - timedelta(hours=JOB_LOOKBACK_HOURS)
    problems, seen = [], 0
    with session_scope(engine) as s:
        for model, prefix in ((JobRun, ""), (SalesJobRun, "Field Sales ")):
            latest = {}
            for r in s.scalars(select(model).where(model.started_at >= since).order_by(model.id)):
                latest[r.job] = r
            for job, r in latest.items():
                seen += 1
                started = ensure_utc(r.started_at)
                if r.status == "FAILED":
                    problems.append(f"{prefix}{job} failed")
                elif r.status == "PARTIAL":
                    problems.append(f"{prefix}{job} partial")
                elif r.status == "RUNNING" and started and now_utc() - started > timedelta(hours=2):
                    problems.append(f"{prefix}{job} running > 2 h")
    if problems:
        return Result("Jobs", Status.FAIL, "; ".join(problems))
    return Result("Jobs", Status.OK, f"{seen} job(s) in the last {JOB_LOOKBACK_HOURS} h, none failed")


def check_security(engine: Engine) -> Result:
    from database.connection import session_scope
    from database.models.audit import UserActivityLog

    since = now_utc() - timedelta(hours=24)
    with session_scope(engine) as s:
        failed = s.scalar(select(func.count()).select_from(UserActivityLog).where(
            UserActivityLog.action == "LOGIN", UserActivityLog.outcome.in_(("FAILED", "DENIED")),
            UserActivityLog.occurred_at >= since))
    if failed >= FAILED_LOGINS_WARN:
        return Result("Sign-in", Status.WARN, f"{failed} failed / refused sign-ins in 24 h")
    return Result("Sign-in", Status.OK, f"{failed} failed / refused sign-ins in 24 h")


def check_bootstrap(engine: Engine) -> Result:
    from database.connection import session_scope
    from security import bootstrap

    with session_scope(engine) as s:
        left = bootstrap.leftover(s)
    return Result("Bootstrap account", Status.WARN if left else Status.OK, " ".join(left) or "no bootstrap leftovers")


def check_device_key(settings: Settings) -> Result:
    """SEC-03: Module 2 stores phones only as keyed codes (sales/geo.device_code). Without APP_SECRET_KEY the key is a
    public constant and the codes could be reversed. (Changing the key later changes every code: set it once.)"""
    key = settings.api.secret_key
    if key is None or not key.get_secret_value():
        return Result("Device code key", Status.WARN, "APP_SECRET_KEY is not set: Field Sales phone codes use a public key")
    return Result("Device code key", Status.OK, "set")


def check_log_errors(settings: Settings) -> Result:
    """ERROR / CRITICAL lines of the JSON application log in the last 24 h (only the newest 5 MB are read)."""
    path = settings.logging.dir / settings.logging.file_name
    if not path.is_file():
        return Result("App log", Status.OK, "no log file yet")
    since = (now_utc() - timedelta(hours=24)).isoformat()
    with path.open("rb") as fh:
        fh.seek(max(0, path.stat().st_size - LOG_TAIL_BYTES))
        lines = fh.read().decode("utf-8", errors="replace").splitlines()
    errors = 0
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("level") in ("ERROR", "CRITICAL") and str(rec.get("ts", "")) >= since:
            errors += 1
    return Result("App log", Status.WARN if errors >= LOG_ERRORS_WARN else Status.OK, f"{errors} error line(s) in 24 h")


POCKET_EMPLOYEES_WARN_HOURS = 3        # employee master is synced hourly
POCKET_ATTENDANCE_WARN_HOURS = 1       # attendance every 15 minutes, 07:00-22:00 IST


def check_pocket_hrms(engine: Engine, now=None) -> Result:
    """Pocket HRMS sync (Module 3): last successful employee / attendance sync, a rejected token, a partial response."""
    from database.connection import session_scope
    from database.models.staff import PocketSyncRun
    from integrations.pockethrms.auth import AuthenticationManager

    now = now or now_utc()
    with session_scope(engine) as s:
        latest = {t: s.scalar(select(PocketSyncRun).where(PocketSyncRun.sync_type == t).order_by(PocketSyncRun.id.desc()))
                  for t in ("EMPLOYEES", "ATTENDANCE")}
        ok = {t: s.scalar(select(PocketSyncRun).where(PocketSyncRun.sync_type == t, PocketSyncRun.status == "SUCCESS")
                          .order_by(PocketSyncRun.id.desc())) for t in ("EMPLOYEES", "ATTENDANCE")}
        snap = {t: (r.status, r.error_kind, r.details) if r else None for t, r in latest.items()}
        done = {t: ensure_utc(r.finished_at) if r and r.finished_at else None for t, r in ok.items()}
    if not AuthenticationManager().is_configured:
        if any(snap.values()):
            return Result("Pocket HRMS", Status.FAIL, "POCKET_HRMS_AUTH_TOKEN is not set, but syncs ran before")
        return Result("Pocket HRMS", Status.OK, "not set up (no token configured)")
    problems, warnings = [], []
    for t, last in snap.items():
        if last and last[0] == "FAILED" and last[1] in ("AUTH_FAILED", "FORBIDDEN"):
            problems.append(f"{t.lower()} sync: token rejected ({last[1]})")
        elif last and last[0] == "FAILED":
            warnings.append(f"last {t.lower()} sync failed ({last[1] or 'error'})")
    emp_details = json.loads(snap["EMPLOYEES"][2]) if snap["EMPLOYEES"] and snap["EMPLOYEES"][2] else {}
    if emp_details.get("warning"):
        warnings.append("last employee master response looked partial")
    ist_hour = now.astimezone(IST).hour
    for t, limit in (("EMPLOYEES", POCKET_EMPLOYEES_WARN_HOURS), ("ATTENDANCE", POCKET_ATTENDANCE_WARN_HOURS)):
        if done[t] is None:
            problems.append(f"no successful {t.lower()} sync yet")
            continue
        age = (now - done[t]).total_seconds() / 3600
        if age > 26:
            problems.append(f"{t.lower()} last synced {age:.0f} h ago")
        elif age > limit and (t == "EMPLOYEES" or 8 <= ist_hour < 22):
            warnings.append(f"{t.lower()} last synced {age:.1f} h ago")
    with session_scope(engine) as s:          # phase P11 endpoints: warnings only (nothing depends on them yet)
        for t in ("DAY_STATUS", "HOLIDAYS", "REPORTING_LINES", "LOOKUPS"):
            r = s.scalar(select(PocketSyncRun).where(PocketSyncRun.sync_type == t).order_by(PocketSyncRun.id.desc()))
            if r is not None and r.status == "FAILED":
                warnings.append(f"last {t.lower().replace('_', ' ')} sync failed ({r.error_kind or 'error'})")
    if problems:
        return Result("Pocket HRMS", Status.FAIL, "; ".join(problems + warnings))
    if warnings:
        return Result("Pocket HRMS", Status.WARN, "; ".join(warnings))
    return Result("Pocket HRMS", Status.OK, "employee master and attendance up to date")


def check_deployment(settings: Settings) -> Result:
    """The last line of deployments.jsonl, written by deploy/scripts/sync_from_github.ps1."""
    path = settings.logging.dir / "deployments.jsonl"
    if not path.is_file():
        return Result("Deployment", Status.OK, "no deployment recorded yet")
    lines = [ln for ln in path.read_text(encoding="utf-8-sig", errors="replace").splitlines() if ln.strip()]
    try:
        last = json.loads(lines[-1]) if lines else {}
    except ValueError:
        return Result("Deployment", Status.WARN, "last deployment record is unreadable")
    result = last.get("result", "?")
    detail = f"{result}: {str(last.get('sha', '?'))[:12]} at {last.get('finished') or last.get('started') or '?'}"
    if last.get("step"):
        detail += f" (step {last['step']})"
    return Result("Deployment", Status.OK if result in ("success", "skipped") else Status.FAIL, detail)


def run(settings: Settings, engine: Engine, web: bool = True, alert: bool = False, web_url: str | None = None) -> list[Result]:
    checks = [lambda: check_database(engine, settings), lambda: check_backup(engine, settings), lambda: check_disk(settings),
              lambda: check_jobs(engine), lambda: check_security(engine), lambda: check_bootstrap(engine), lambda: check_device_key(settings), lambda: check_log_errors(settings),
              lambda: check_deployment(settings), lambda: check_pocket_hrms(engine)]
    if web:
        checks.insert(0, lambda: check_web(settings, web_url))
    results = []
    for check in checks:
        try:
            results.append(check())
        except Exception as exc:  # a broken check must not hide the others
            results.append(Result(getattr(check, "__name__", "check"), Status.FAIL, f"check error: {type(exc).__name__}"))
    if alert:
        maybe_alert(settings, engine, results)
    return results


def _state_file(settings: Settings) -> Path:
    return settings.storage.area("locks") / "monitor_state.json"


def maybe_alert(settings: Settings, engine: Engine, results: list[Result]) -> str | None:
    """Email HR-IT when something is not OK. The same problem set is re-sent at most every REALERT_HOURS hours;
    recovery is reported once. Returns what happened (None = nothing to send)."""
    from daily.jobs import alert
    from database.connection import session_scope

    bad = sorted(f"{r.name}: {r.detail}" for r in results if r.status is not Status.OK)
    signature = " | ".join(f"{r.name}={r.status}" for r in results if r.status is not Status.OK)
    state_path = _state_file(settings)
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    now = now_utc()
    last_at = state.get("at")
    recent = bool(last_at) and (now - ensure_utc(datetime.fromisoformat(last_at))) < timedelta(hours=REALERT_HOURS)
    if not bad:
        if state.get("signature"):
            with session_scope(engine) as s:
                outcome = alert(s, settings, "Monitoring: all checks OK again", "All monitoring checks are OK again.")
            _save_state(state_path, {})
            return outcome
        return None
    if state.get("signature") == signature and recent:
        return None
    body = "Monitoring found problems:<br>" + "<br>".join(_escape(b) for b in bad)
    with session_scope(engine) as s:
        outcome = alert(s, settings, f"Monitoring: {len(bad)} problem(s)", body)
    _save_state(state_path, {"signature": signature, "at": now.isoformat()})
    return outcome


def _save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")


def _escape(text: str) -> str:
    from markupsafe import escape

    return str(escape(text))


def as_dicts(results: list[Result]) -> list[dict]:
    return [{**asdict(r), "status": str(r.status)} for r in results]
