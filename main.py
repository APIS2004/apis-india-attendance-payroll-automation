"""Command-line entry point for administrative tasks.

    python main.py check                 Validate config, storage and database
    python main.py init-db               Apply migrations and sync roles/permissions
    python main.py create-user ...       Create a local user (password prompted, never echoed)
    python main.py set-password ...      Reset a password (also unlocks)
    python main.py unlock-user ...       Clear a lock-out after wrong passwords
    python main.py list-users            Users and lock state
    python main.py restore [--yes]       Put the newest (or --file) backup back as the database
    python main.py upload FILE           Process one day's file and email the reports
    python main.py serve                 Start the app (UI + API)
    python main.py sales-fetch-bizom     Download yesterday's Bizom reports (20447 / 4218 / 6472) into the Field Sales inbox
    python main.py monitor [--alert]     Operational checks (exit 0 ok / 1 warn / 2 fail)
    python main.py db-profile --sqlite F What in a SQLite file PostgreSQL would reject (read-only)
    python main.py db-copy --sqlite F    Copy a SQLite file into the PostgreSQL profile, then verify (dry run unless --yes)
    python main.py db-copy-back --to F   Copy the PostgreSQL database into a NEW SQLite file, then verify (rollback)
"""

from __future__ import annotations

import argparse
import getpass

from core.config import get_settings
from core.exceptions import AppError
from core.logging_setup import configure_logging
from core.paths import PROJECT_ROOT


def _engine():
    from database.connection import create_db_engine

    return create_db_engine(get_settings())


def cmd_check(_: argparse.Namespace) -> int:
    from monitoring.health import Status, run_all

    settings = get_settings()
    try:
        engine = _engine()
    except AppError as exc:
        print(f"Database configuration error: {exc}")
        engine = None
    results = run_all(settings, engine)
    width = max(len(r.name) for r in results)
    for r in results:
        print(f"[{r.status:<4}] {r.name:<{width}}  {r.detail}")
    return 1 if any(r.status is Status.FAIL for r in results) else 0


def cmd_init_db(_: argparse.Namespace) -> int:
    from database.connection import session_scope
    from database.migrate import upgrade_to_head
    from database.repositories.security_repository import SecurityRepository

    settings = get_settings()
    engine = _engine()
    upgrade_to_head(engine)
    with session_scope(engine) as session:
        counts = SecurityRepository(session).sync_roles_and_permissions(settings.security)
        from ingestion import registry
        counts["sources"] = registry.sync(session)
    with session_scope(engine) as session:
        from security.bootstrap import ensure_bootstrap_admin
        created = ensure_bootstrap_admin(session)
    print(f"Database ready. Access roles synced: {counts}")
    if created:
        print(f"First Administrator '{created}' created from APP_BOOTSTRAP_PASSWORD; the password must be changed at first "
              "sign-in. Remove APP_BOOTSTRAP_PASSWORD from .env afterwards.")
    return 0


def cmd_create_user(args: argparse.Namespace) -> int:
    from database.connection import session_scope
    from database.repositories.security_repository import SecurityRepository
    from security.audit import record_activity
    from security.authentication import hash_password, validate_password_policy
    from security.permissions import Role

    settings = get_settings()
    roles = [r.upper() for r in (args.role or ["ADMIN"])]
    invalid = [r for r in roles if r not in Role.__members__]
    if invalid:
        print(f"Unknown role(s): {invalid}. Valid: {list(Role.__members__)}")
        return 2
    if "HOD" in roles and not args.department:
        print("HOD users need at least one --department.")
        return 2

    import os

    if args.password_env:
        password = os.environ.get(args.password_env, "")
        if not password:
            print(f"Environment variable {args.password_env} is empty.")
            return 2
    else:
        password = getpass.getpass("Password: ")
    problems = validate_password_policy(password, settings.session.min_password_length)
    if problems and not args.allow_weak_password:
        print("Password rejected: " + "; ".join(problems))
        return 2
    if problems:
        print("WARNING: weak password accepted on request (" + "; ".join(problems) + ").")
    if not args.password_env and getpass.getpass("Confirm password: ") != password:
        print("Passwords do not match.")
        return 2

    with session_scope(_engine()) as session:
        repo = SecurityRepository(session)
        user = repo.create_user(
            username=args.username,
            display_name=args.display_name or args.username,
            password_hash=hash_password(password),
            roles=roles,
            departments=args.department,
            email=args.email,
            created_by=f"cli:{getpass.getuser()}",
        )
        record_activity(
            session, "USER_CREATE", "SUCCESS", user_id=user.user_id, username=user.username,
            detail={"roles": roles, "departments": args.department or [], "via": "cli"},
        )
        print(f"Created user {user.username!r} (id {user.user_id}) with roles {roles}")
    return 0


def cmd_set_password(args: argparse.Namespace) -> int:
    """Reset a user's password (also unlocks the account). For HR/IT when someone forgets it."""
    import os

    from database.connection import session_scope
    from database.repositories.security_repository import SecurityRepository
    from security.audit import record_activity
    from security.authentication import hash_password, validate_password_policy

    settings = get_settings()
    if args.password_env:
        password = os.environ.get(args.password_env, "")
        if not password:
            print(f"Environment variable {args.password_env} is empty.")
            return 2
    else:
        password = getpass.getpass("New password: ")
    problems = validate_password_policy(password, settings.session.min_password_length)
    if problems and not args.allow_weak_password:
        print("Password rejected: " + "; ".join(problems))
        return 2
    if problems:
        print("WARNING: weak password accepted on request (" + "; ".join(problems) + ").")
    if not args.password_env and getpass.getpass("Confirm password: ") != password:
        print("Passwords do not match.")
        return 2
    with session_scope(_engine()) as session:
        user = SecurityRepository(session).get_user_by_username(args.username)
        if user is None:
            print(f"No user {args.username!r}.")
            return 2
        user.password_hash = hash_password(password)
        user.failed_login_count = 0
        user.locked_until = None
        record_activity(session, "PASSWORD_RESET", "SUCCESS", user_id=user.user_id, username=user.username, detail={"via": "cli"})
        print(f"Password of {user.username!r} changed; the account is unlocked.")
    return 0


def cmd_unlock_user(args: argparse.Namespace) -> int:
    """Clear a lock-out after too many wrong passwords (otherwise it ends by itself after lockout_minutes)."""
    from database.connection import session_scope
    from database.repositories.security_repository import SecurityRepository
    from security.audit import record_activity

    with session_scope(_engine()) as session:
        user = SecurityRepository(session).get_user_by_username(args.username)
        if user is None:
            print(f"No user {args.username!r}.")
            return 2
        was = user.locked_until is not None
        user.failed_login_count = 0
        user.locked_until = None
        record_activity(session, "USER_UNLOCK", "SUCCESS", user_id=user.user_id, username=user.username, detail={"via": "cli"})
        print(f"User {user.username!r} unlocked." if was else f"User {user.username!r} was not locked; failed-attempt count reset.")
    return 0


def cmd_list_users(_: argparse.Namespace) -> int:
    from database.connection import session_scope
    from database.repositories.security_repository import SecurityRepository
    from core.timeutils import ensure_utc, now_utc

    with session_scope(_engine()) as session:
        now = now_utc()
        for u in SecurityRepository(session).list_users():
            lock = ensure_utc(u.locked_until)
            state = "LOCKED" if lock and lock > now else ("active" if u.is_active else "inactive")
            print(f"{u.username:<20} {state:<9} last sign-in: {u.last_login_at or '-'}")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from core.config import LOOPBACK_HOSTS

    settings = get_settings()
    api = settings.api
    host = args.host or api.host
    if settings.auth.mode == "none" and host not in LOOPBACK_HOSTS:
        print("Refusing to start: auth.mode 'none' (no login) may only listen on localhost. "
              "Use auth.mode 'local' (or AUTH_MODE=local) to serve other machines.")
        return 2
    if settings.auth.mode == "none":
        print("No-login mode: every request acts as the configured local operator (localhost only).")
    if settings.jobs.pocket_sync_minutes and not getattr(args, "demo", False):
        from integrations.pockethrms import autoloop

        loop = autoloop.start(settings, _engine())
        print(f"Pocket HRMS auto-sync: every {settings.jobs.pocket_sync_minutes} min" if loop
              else "Pocket HRMS auto-sync: off (POCKET_HRMS_AUTH_TOKEN is not set)")
    uvicorn.run(
        "api.main:create_app", factory=True,
        host=host, port=args.port or api.port,
        reload=args.reload, reload_dirs=[str(PROJECT_ROOT)] if args.reload else None,
        log_config=None,  # keep the application's structured logging
        # Behind nginx (deploy/nginx): take the client address and https from X-Forwarded-* - but only when the request
        # comes from this machine, so nobody on the LAN can fake their address (sign-in rate limits are per client).
        proxy_headers=True, forwarded_allow_ips="127.0.0.1",
    )
    return 0


def _upload(paths, replace: bool, mode: str | None = None, master=None) -> int:
    from daily import mail
    from daily.analysis import FileError
    from daily.service import AlreadyUploaded, upload_files_and_send
    from database.connection import session_scope

    settings = get_settings()
    actor = f"cli:{getpass.getuser()}"
    try:
        with session_scope(_engine()) as session:
            if master is not None:
                from daily import employees as emp
                from daily import routing

                data = master.read_bytes()
                res = emp.import_rows(session, emp.read_master_file(master.name, data), actor)
                extras = emp.read_routing_extras(master.name, data)
                if extras:
                    routing.apply_workbook(session, settings, extras, actor)
                print(f"Employee master: {res.added} added, {res.updated} updated, {res.unchanged} unchanged.")
                if not paths:
                    return 0
            upload, items, note = upload_files_and_send(session, settings, [(p.name, p.read_bytes()) for p in paths],
                                                        actor, replace=replace, mode=mode)
            print(f"{upload.report_date:%d-%b-%Y}: {upload.employees} employees processed.")
            for i in items:
                print(f"  email {i.recipient_name} <{i.to_addrs or '-'}>: {i.status} {i.note or ''}".rstrip())
            if note:
                print(f"  {note}")
            failed = any(i.status == mail.FAILED for i in items)
    except (FileError, AlreadyUploaded) as exc:
        print(f"Not processed: {exc}")
        return 3
    except Exception as exc:  # employee master problems
        from daily.employees import EmployeeError

        if not isinstance(exc, EmployeeError):
            raise
        print(f"Employee master not imported: {exc}")
        return 3
    return 1 if failed else 0


def cmd_upload(args: argparse.Namespace) -> int:
    """Upload one day's Pocket HRMS Attendance Summary and/or Permission Report from the command
    line (for scheduling). Emails are prepared and - unless approval is required - sent."""
    from pathlib import Path

    paths = [Path(f) for f in args.files]
    master = Path(args.master) if args.master else None
    missing = [p for p in paths + ([master] if master else []) if not p.is_file()]
    if missing:
        print(f"File not found: {missing[0]}")
        return 2
    if not paths and master is None:
        print("Give at least one file.")
        return 2
    return _upload(paths, args.replace, args.send, master)


def cmd_watch(args: argparse.Namespace) -> int:
    """Watch a folder: each new .xlsx/.csv dropped there is uploaded like the Upload page does, then moved to
    'processed' (or 'failed' with a .txt note). Stop with Ctrl+C."""
    import contextlib
    import io
    import shutil
    import time
    from pathlib import Path

    folder = Path(args.folder)
    if not folder.is_dir():
        print(f"Folder not found: {folder}")
        return 2
    done, failed = folder / "processed", folder / "failed"
    done.mkdir(exist_ok=True)
    failed.mkdir(exist_ok=True)
    sizes: dict[Path, int] = {}
    print(f"Watching {folder} every {args.interval}s for Pocket HRMS files (Ctrl+C to stop).")
    while True:
        for f in sorted(folder.iterdir()):
            if not f.is_file() or f.suffix.lower() not in (".xlsx", ".csv") or f.name.startswith("~$"):
                continue
            stat = f.stat()
            settled = time.time() - stat.st_mtime >= 10
            if sizes.get(f) != stat.st_size and not settled:   # may still be being written
                sizes[f] = stat.st_size
                continue
            sizes.pop(f, None)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = _upload([f], replace=False)
            print(out.getvalue().rstrip())
            target = (done if code in (0, 1) else failed) / f.name
            shutil.move(str(f), target)
            if code not in (0, 1):
                target.with_suffix(target.suffix + ".txt").write_text(out.getvalue(), encoding="utf-8")
        if args.once:
            return 0
        time.sleep(args.interval)


def cmd_gmail_auth(args: argparse.Namespace) -> int:
    """Connect the Gmail API once: sign in as the sender mailbox; the refresh token goes into .env."""
    import os
    import secrets as _secrets
    import webbrowser
    from pathlib import Path

    from daily import gmail_auth as ga

    env_path = PROJECT_ROOT / ".env"
    try:
        client = ga.client_from(dict(os.environ), Path(args.client_json) if args.client_json else None)
    except ga.GmailAuthError as exc:
        print(exc)
        return 2
    redirect = f"http://localhost:{args.port}/oauth2callback"
    state = _secrets.token_urlsafe(24)
    verifier, challenge = ga.pkce()
    url = ga.auth_url(client, redirect, state, challenge, args.login_hint)
    print("1. Sign in with the SENDER mailbox (the one the daily emails come from) and allow 'Send email on your behalf'.")
    print(f"   If Google says redirect_uri_mismatch: add {redirect} under Authorized redirect URIs of the OAuth client.")
    print("2. If the browser does not open, paste this address into it:")
    print(f"   {url}")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        code = ga.wait_for_code(args.port, state, timeout=args.timeout)
        refresh, mailbox = ga.exchange(client, code, redirect, verifier)
    except ga.GmailAuthError as exc:
        print(f"Not connected: {exc}")
        return 3
    if args.client_json:
        ga.set_env_value(env_path, "GMAIL_CLIENT_ID", client.client_id)
        ga.set_env_value(env_path, "GMAIL_CLIENT_SECRET", client.client_secret)
    ga.set_env_value(env_path, "GMAIL_REFRESH_TOKEN", refresh)
    print(f"Gmail connected{f' as {mailbox}' if mailbox else ''}. The refresh token is saved in {env_path} (not shown, never committed).")
    if mailbox:
        from daily.settings_store import get_email_settings, save_email_settings
        from database.connection import session_scope

        settings = get_settings()
        with session_scope(_engine()) as session:
            cfg = get_email_settings(session, settings)
            save_email_settings(session, cfg.model_copy(update={"sender": mailbox}), "cli:gmail-auth")
        print(f"Settings: sender = {mailbox}. Restart the app so it reads the new token.")
    return 0


def _date_arg(value: str | None):
    from datetime import date

    return date.fromisoformat(value) if value else None


def cmd_run_daily(args: argparse.Namespace) -> int:
    """The 09:30 job (Windows Task Scheduler): yesterday's files from the inbox -> analyse -> verify -> send.
    Exit 0 = success, 1 = some emails failed (retry later), 3 = failed (alert sent), 4 = already running."""
    from pathlib import Path

    from daily import jobs

    try:
        r = jobs.run_daily(get_settings(), _engine(), _date_arg(args.date), Path(args.inbox) if args.inbox else None,
                           args.send, trigger="CLI" if args.manual else "SCHEDULED", actor=f"cli:{getpass.getuser()}")
    except jobs.JobLocked as exc:
        print(exc)
        return 4
    except Exception as exc:
        print(f"Daily job failed: {type(exc).__name__}: {exc}")
        return 3
    print(f"Daily job {r['date']}: {r['status']} | processed {r.get('processed', [])} | emails {r.get('emails', {})}"
          + (f" | {r['problem']}" if r.get("problem") else ""))
    return {"SUCCESS": 0, "PARTIAL": 1}.get(r["status"], 3)


def cmd_backup(args: argparse.Namespace) -> int:
    from daily import jobs

    try:
        r = jobs.backup(get_settings(), _engine(), trigger="CLI" if args.manual else "SCHEDULED", actor=f"cli:{getpass.getuser()}")
    except jobs.JobLocked as exc:
        print(exc)
        return 4
    except Exception as exc:
        print(f"Backup failed: {type(exc).__name__}: {exc}")
        return 3
    print(f"Backup OK: {r['file']} ({r['bytes']:,} bytes, integrity {r['integrity']}, {r['pruned']} old copies removed)")
    return 0


def _in_use(db) -> bool:
    """True when another process has the database file open (Windows refuses to rename an open file)."""
    import os

    probe = db.with_name(db.name + ".restore-probe")
    try:
        os.rename(db, probe)
    except OSError:
        return True
    os.rename(probe, db)
    return False


def _restore_postgres(settings, args) -> int:
    """Put a pg_dump backup back into the PostgreSQL database (pg_restore --clean). For a point in time, use the
    base backup + WAL archive procedure in the runbook instead."""
    import subprocess
    from pathlib import Path

    from sqlalchemy import text

    from daily.jobs import pg_env, pg_tool

    folder = settings.storage.area("backups")
    if args.file:
        src = Path(args.file)
    else:
        copies = sorted(folder.glob("attendance_*.dump"))
        if not copies:
            print(f"No PostgreSQL backups in {folder}.")
            return 2
        src = copies[-1]
    if not src.is_file():
        print(f"Backup file not found: {src}")
        return 2
    listing = subprocess.run([pg_tool("pg_restore"), "--list", str(src)], capture_output=True, text=True, timeout=600)
    if listing.returncode != 0:
        print(f"Backup {src.name} cannot be read ({listing.stderr.strip()[:200]}); not restored.")
        return 3
    print(f"Backup: {src} (readable)")
    print(f"Target: PostgreSQL database from DB_NAME (profile {settings.database.name}); its tables will be replaced.")
    if not args.yes:
        print("Dry run only. Stop the app and the scheduled tasks, then run again with --yes.")
        return 0
    engine = _engine()
    with engine.connect() as c:
        others = c.execute(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                                "AND pid <> pg_backend_pid()")).scalar()
    engine.dispose()
    if others:
        print(f"The database is in use ({others} other connection(s)). Stop the app service and the scheduled tasks first.")
        return 4
    conn_args, env = pg_env(settings)
    run = subprocess.run([pg_tool("pg_restore"), *conn_args, "--clean", "--if-exists", "--no-owner",
                          "--single-transaction", str(src)], env=env, capture_output=True, text=True, timeout=7200)
    if run.returncode != 0:
        print(f"Restore failed (nothing changed: one transaction): {run.stderr.strip()[:300]}")
        return 3
    print("Restored.")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    """Put a backup back as the live database. Stop the app service and the scheduled tasks first.
    The current database is kept next to it as <name>.before-restore-<time>.db, so the restore can be undone."""
    import shutil
    import sqlite3
    from datetime import datetime
    from pathlib import Path

    settings = get_settings()
    if settings.database.backend == "postgresql":
        return _restore_postgres(settings, args)
    folder = settings.storage.area("backups")
    if args.file:
        src = Path(args.file)
    else:
        copies = sorted(folder.glob("attendance_*.db"))
        if not copies:
            print(f"No backups in {folder}.")
            return 2
        src = copies[-1]
    if not src.is_file():
        print(f"Backup file not found: {src}")
        return 2
    con = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    try:
        check = con.execute("PRAGMA integrity_check").fetchone()[0]
        days = con.execute("select count(*) from day_upload").fetchone()[0]
    finally:
        con.close()
    if check != "ok":
        print(f"Backup {src.name} is damaged ({check}); not restored.")
        return 3
    target = Path(settings.database.path)
    print(f"Backup: {src} (integrity ok, {days} uploads)")
    print(f"Target: {target}")
    if not args.yes:
        print("Dry run only. Stop the app and the scheduled tasks, then run again with --yes.")
        return 0
    if target.exists() and _in_use(target):
        print("The database is in use. Stop the app service and the scheduled tasks first, then run restore again.")
        return 4
    keep = None
    if target.exists():
        keep = target.with_name(f"{target.stem}.before-restore-{datetime.now():%Y%m%d_%H%M%S}.db")
        shutil.copy2(target, keep)
        for extra in ("-wal", "-shm"):
            side = Path(str(target) + extra)
            if side.exists():
                shutil.copy2(side, Path(str(keep) + extra))
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    dest = sqlite3.connect(str(target))
    try:
        source.backup(dest)                       # page-by-page copy through SQLite (handles the WAL files correctly)
        dest.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        source.close()
        dest.close()
    print(f"Restored. Previous database kept as {keep}." if keep else "Restored.")
    return 0


# ---------------------------------------------------------------------------- SQLite <-> PostgreSQL (blueprint 17)
def _print_profile(report) -> None:
    print(f"Revision {report.revision}; {sum(report.tables.values()):,} rows in {len(report.tables)} tables; "
          f"{len(report.errors)} error(s), {len(report.findings) - len(report.errors)} warning(s).")
    for f in report.findings:
        print(f"  [{f.severity:<5}] {f.table}.{f.column}: {f.kind} x {f.count:,} (rowids {f.rowids})")


def _snapshot(src, folder):
    """A consistent copy of a SQLite file (SQLite's online backup; the source is opened read-only and never changed)."""
    import sqlite3
    from datetime import datetime

    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / f"source_{datetime.now():%Y%m%d_%H%M%S}.db"
    a = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True)
    b = sqlite3.connect(str(dest))
    try:
        a.backup(b)
    finally:
        a.close()
        b.close()
    return dest


def cmd_db_profile(args: argparse.Namespace) -> int:
    import json
    from pathlib import Path

    from database.transfer import TransferError, profile_sqlite

    try:
        report = profile_sqlite(Path(args.sqlite))
    except TransferError as exc:
        print(exc)
        return 2
    _print_profile(report)
    if args.json:
        Path(args.json).write_text(json.dumps(report.as_dict(), indent=2), encoding="utf-8")
    return 1 if report.errors else 0


def cmd_db_copy(args: argparse.Namespace) -> int:
    """SQLite -> PostgreSQL. Works on a snapshot of the given file (migrated to head), never on the file itself."""
    import json
    from datetime import datetime
    from pathlib import Path

    from database.connection import create_db_engine
    from database.migrate import upgrade_to_head
    from database.transfer import TransferError, copy_database, profile_sqlite, quarantine_writer, sqlite_engine

    settings = get_settings()
    if settings.database.backend != "postgresql":
        print("The target is the active database profile, and it is not PostgreSQL. Set DB_PROFILE=postgresql first.")
        return 2
    src = Path(args.sqlite)
    if not src.is_file():
        print(f"SQLite file not found: {src}")
        return 2
    folder = settings.storage.area("transfer")
    snap = _snapshot(src, folder)
    work = sqlite_engine(snap, read_only=False)
    upgrade_to_head(work)
    work.dispose()
    report = profile_sqlite(snap)
    _print_profile(report)
    if report.errors and not args.quarantine:
        print("Not copied: fix the errors at the source, or run again with --quarantine to set those rows aside "
              "(they are written to a file on this server and listed in the report).")
        return 3
    print(f"Source snapshot: {snap}")
    print(f"Target: PostgreSQL database from DB_NAME (profile {settings.database.name}); it will be EMPTIED and refilled.")
    if not args.yes:
        print("Dry run only. Run again with --yes to copy.")
        return 0
    target = create_db_engine(settings)
    upgrade_to_head(target)
    stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
    sink = quarantine_writer(folder / f"quarantine_{stamp}.jsonl") if args.quarantine and report.errors else None
    try:
        result = copy_database(sqlite_engine(snap, read_only=True), target,
                               quarantine=report.bad_rows() if sink else None, quarantine_sink=sink,
                               progress=lambda t, n: print(f"  {t}: {n:,}"))
    except TransferError as exc:
        print(f"Copy failed: {exc}")
        return 3
    out = folder / f"copy_report_{stamp}.json"
    out.write_text(json.dumps({"profile": report.as_dict(), "copy": result.as_dict()}, indent=2), encoding="utf-8")
    print(f"Copied and verified: {sum(result.copied.values()):,} rows in {len(result.copied)} tables, every table "
          f"identical. Set aside: {sum(result.quarantined.values()):,}. Report: {out}")
    return 0


def cmd_db_copy_back(args: argparse.Namespace) -> int:
    """PostgreSQL -> a NEW SQLite file (the rollback path). The PostgreSQL database is only read."""
    from pathlib import Path

    from database.connection import create_db_engine
    from database.migrate import upgrade_to_head
    from database.transfer import TransferError, copy_database, sqlite_engine

    settings = get_settings()
    if settings.database.backend != "postgresql":
        print("The source is the active database profile, and it is not PostgreSQL. Set DB_PROFILE=postgresql first.")
        return 2
    dest = Path(args.to)
    if dest.exists():
        print(f"{dest} exists. The rollback copy always goes into a new file; choose another name.")
        return 2
    if not args.yes:
        print(f"Dry run only. Would copy the PostgreSQL database into the new file {dest}. Run again with --yes.")
        return 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    target = sqlite_engine(dest, read_only=False)
    upgrade_to_head(target)
    try:
        result = copy_database(create_db_engine(settings), target, progress=lambda t, n: print(f"  {t}: {n:,}"))
    except TransferError as exc:
        print(f"Copy failed: {exc}")
        return 3
    print(f"Copied and verified: {sum(result.copied.values()):,} rows in {len(result.copied)} tables into {dest}.")
    return 0


def _month_already_done(module: str, month: str) -> bool:
    """CQ-13: a scheduled month-end run (no --month) does nothing when that month was already generated successfully,
    so a task that fires more than once a month never replaces HR's pending month-end approvals. --manual always runs."""
    from sqlalchemy import select

    from database.connection import session_scope
    from database.models.daily import JobRun
    from database.models.sales import SalesJobRun

    model = JobRun if module == "M1" else SalesJobRun
    with session_scope(_engine()) as s:
        return s.scalar(select(model.id).where(model.job == "MONTHLY", model.target == month, model.status == "SUCCESS")
                        .limit(1)) is not None


def cmd_monthly(args: argparse.Namespace) -> int:
    from daily import jobs, monthly

    if not args.manual and not args.month and _api_mode_on():
        return _month_end_api_mode(monthly.previous_month())
    if not args.manual and not args.month and _month_already_done("M1", monthly.previous_month()):
        print(f"Monthly {monthly.previous_month()}: already generated - skipped (use --manual or --month to run again)")
        return 0

    try:
        r = monthly.generate(get_settings(), _engine(), args.month, args.send, trigger="CLI" if args.manual else "SCHEDULED",
                             actor=f"cli:{getpass.getuser()}")
    except jobs.JobLocked as exc:
        print(exc)
        return 4
    print(f"Monthly {r['month']}: {r['status']} | days {r.get('days')} | employees {r.get('employees')} | "
          f"attendance {r.get('attendance_pct')}% | emails {r.get('emails')}" + (f" | {r['problem']}" if r.get("problem") else ""))
    return {"SUCCESS": 0, "PARTIAL": 1}.get(r["status"], 3)


def _api_mode_on() -> bool:
    from daily import apimode
    from database.connection import session_scope

    with session_scope(_engine()) as s:
        return apimode.is_on(s)


def _month_end_api_mode(month: str) -> int:
    """API mode: the month-end waits for the month's Permission Report (uploaded on the 1st at about 1 PM), which starts
    it straight away; this scheduled run only finishes it if that run did not. Exit 0 = done or waiting."""
    from daily import jobs, month_end

    try:
        r = month_end.scheduled(get_settings(), _engine(), month, actor=f"cli:{getpass.getuser()}")
    except jobs.JobLocked as exc:
        print(exc)
        return 4
    except Exception as exc:
        print(f"Month-end {month} failed: {type(exc).__name__}: {exc}")
        return 3
    print(f"Month-end {month}: {r['status']}" + (f" | {r['note']}" if r.get("note") else f" | {r.get('monthly')}"))
    return {"WAITING": 0, "DONE": 0, "SUCCESS": 0, "PARTIAL": 1}.get(r["status"], 3)


def cmd_payslips(args: argparse.Namespace) -> int:
    """Module 4: share the payslips of a LOCKED payroll run with employees (only those not yet sent).
    Exit 0 = all sent (or nothing to send), 1 = some failed, 2 = no such run, 3 = blocked (not locked / policy draft)."""
    from database.connection import session_scope
    from database.models.payroll import PayrollRun
    from payroll import dispatch
    from payroll.runs import RunError
    from sqlalchemy import select

    with session_scope(_engine()) as s:
        q = select(PayrollRun).where(PayrollRun.status == "LOCKED")
        run = s.scalar(q.where(PayrollRun.month == args.month) if args.month else q.order_by(PayrollRun.month.desc()))
        if run is None:
            print(f"No locked payroll run{' for ' + args.month if args.month else ''}.")
            return 2
        try:
            r = dispatch.send_payslips(s, get_settings(), run, f"cli:{getpass.getuser()}")
        except RunError as exc:
            print(f"Payslips {run.month}: not sent - {exc}")
            return 3
        print(f"Payslips {run.month} ({r['mode']}): sent now {r['sent'] or 'none'} | all {r['status']}")
        return 1 if r["sent"].get("FAILED") else 0


def cmd_sales_run_daily(args: argparse.Namespace) -> int:
    """Module 2 (Field Sales, Bizom) daily job: yesterday's Bizom files from the Field Sales inbox -> count -> emails.
    Exit 0 = success, 1 = some emails failed, 3 = failed (alert sent), 4 = already running."""
    from sales import jobs

    if args.fetch_bizom:
        if args.date and _date_arg(args.date) != jobs.yesterday_ist():
            print("--fetch-bizom only downloads yesterday's reports; drop --date or download that day by hand.")
            return 3
        f = jobs.fetch_bizom(get_settings(), _engine())
        print(f"Bizom download {f['date']}: saved {sorted(f['saved'])}" + (f" | failed {f['failed']}" if f["failed"] else ""))
    try:
        r = jobs.run_daily(get_settings(), _engine(), _date_arg(args.date), True if args.send else None,
                           trigger="CLI" if args.manual else "SCHEDULED", actor=f"cli:{getpass.getuser()}")
    except jobs.JobLocked as exc:
        print(exc)
        return 4
    except Exception as exc:
        print(f"Field Sales daily job failed: {type(exc).__name__}: {exc}")
        return 3
    print(f"Field Sales daily {r['date']}: {r['status']} | processed {r.get('processed', [])} | emails {r.get('emails', {})}"
          + (f" | {r['problem']}" if r.get("problem") else ""))
    return {"SUCCESS": 0, "PARTIAL": 1}.get(r["status"], 3)


def cmd_sales_fetch_bizom(args: argparse.Namespace) -> int:
    """Module 2: download yesterday's three Bizom reports into the Field Sales inbox. Exit 0 = all three, 1 = some, 3 = none."""
    from sales import jobs

    f = jobs.fetch_bizom(get_settings(), _engine(), headless=False if args.show_browser else None)
    print(f"Bizom download {f['date']}: saved {sorted(f['saved'])}" + (f" | failed {f['failed']}" if f["failed"] else ""))
    return 0 if f["ok"] else (1 if f["saved"] else 3)


def cmd_sales_monthly(args: argparse.Namespace) -> int:
    """Module 2 month-end: prepare the Field Sales month-end emails (sent from the app after approval)."""
    from sales import jobs, monthly

    if not args.manual and not args.month and _month_already_done("M2", monthly.previous_month()):
        print(f"Field Sales monthly {monthly.previous_month()}: already generated - skipped (use --manual or --month to run again)")
        return 0
    try:
        r = monthly.generate(get_settings(), _engine(), args.month, trigger="CLI" if args.manual else "SCHEDULED",
                             actor=f"cli:{getpass.getuser()}")
    except jobs.JobLocked as exc:
        print(exc)
        return 4
    print(f"Field Sales monthly {r['month']}: {r['status']} | days {r.get('days')} | people {r.get('people')} | emails {r.get('emails')}"
          + (f" | {r['problem']}" if r.get("problem") else ""))
    return 0 if r["status"] == "SUCCESS" else 3


def cmd_sales_photos(args: argparse.Namespace) -> int:
    """Module 2 selfie checks: download waiting selfies from Bizom, fingerprint them in memory (never stored), check them."""
    from sales import photos

    if args.recount:
        r = photos.recount(_engine())
        print(f"Looked again at {r['looked_again']} selfies; face count changed for {r['face_count_changed']} | signs: {r.get('signs')}")
        return 0
    total = {"fetched": 0, "done": 0, "failed": 0, "skipped": 0}
    while True:
        r = photos.fetch(_engine(), args.batch)
        for k in total:
            total[k] += r.get(k, 0) or 0
        print(f"  batch: {r.get('fetched', 0)} photos | done {r.get('done', 0)} | failed {r.get('failed', 0)} | skipped {r.get('skipped', 0)}"
              f" | flagged so far {r.get('flagged')}", flush=True)
        if not args.all or not r.get("fetched") or r.get("note"):
            break
    print(f"Selfie checks: {total} | signs: {r.get('signs')}")
    return 0


def cmd_sales_backfill(args: argparse.Namespace) -> int:
    """Module 2: load many past days of Bizom exports from a folder as training data - no emails are prepared."""
    from pathlib import Path

    from sales import backfill

    folder = Path(args.folder)
    if not folder.is_dir():
        print(f"Folder not found: {folder}")
        return 2
    r = backfill.load(_engine(), folder, f"cli:{getpass.getuser()}", replace=args.replace)
    print(f"History files {r['history_files']} | days found {r['days_found']} | loaded {r['days_loaded']} | skipped {r['days_skipped']}")
    for p in r["problems"][:20]:
        print("  -", p)
    print(f"Scores: {r['scores']} | clean-up: {r['purge']}")
    print("Next: 'main.py sales-photos --all' checks the new selfies (downloads them once, keeps only fingerprints).")
    return 0


def cmd_cleanup(args: argparse.Namespace) -> int:
    from daily import jobs, monthly

    try:
        r = monthly.cleanup(get_settings(), _engine(), args.month, args.confirm, trigger="CLI", actor=f"cli:{getpass.getuser()}")
    except jobs.JobLocked as exc:
        print(exc)
        return 4
    if r["status"] == "BLOCKED":
        print(f"Cleanup of {args.month} NOT allowed:")
        for p in r["problems"]:
            print(f"  - {p}")
        return 3
    if r["status"] == "PREVIEW":
        print(f"Cleanup of {args.month} is allowed: {r['days']} day(s) of daily rows and stored files would be removed. "
              f"Run again with --confirm to do it.")
        return 0
    print(f"Cleanup of {args.month} done: {r['rows_deleted']} daily rows deleted, {r['upload_folders_removed']} upload folders removed.")
    return 0


def cmd_monitor(args: argparse.Namespace) -> int:
    """Operational checks (web app, database, backup age, disk, jobs, sign-ins, log errors, last deployment).
    Exit 0 = all OK, 1 = warnings, 2 = failures. --alert emails HR-IT (deduplicated)."""
    import json

    from monitoring.health import Status
    from monitoring.ops import as_dicts, run

    results = run(get_settings(), _engine(), web=not args.no_web, alert=args.alert, web_url=args.url)
    if args.json:
        print(json.dumps(as_dicts(results)))
    else:
        width = max(len(r.name) for r in results)
        for r in results:
            print(f"[{r.status:<4}] {r.name:<{width}}  {r.detail}")
    if any(r.status is Status.FAIL for r in results):
        return 2
    return 1 if any(r.status is Status.WARN for r in results) else 0


def cmd_demo(args: argparse.Namespace) -> int:
    from demo.builder import DEMO_DB, build

    print(f"Building SYNTHETIC demo data ({args.days} days) in {DEMO_DB.parent} ...")
    build(get_settings(), days=args.days)
    print("Done. Start the demo with:  python main.py serve --demo")
    return 0


def cmd_pocket_salary(args: argparse.Namespace) -> int:
    """Latest processed salary from Pocket HRMS (P12, Module 4 groundwork): one call per active employee (or --code).
    Run monthly after payroll is processed. Prints counts only - never amounts. Exit 0 ok, 1 failed, 2 no token, 4 locked."""
    from daily.jobs import JobLocked, job_lock
    from database.connection import session_scope
    from integrations.pockethrms.auth import AuthenticationManager
    from integrations.pockethrms.autosync import LOCK_NAME
    from integrations.pockethrms.mastersync import refresh_salaries

    if not AuthenticationManager().is_configured:
        print("POCKET_HRMS_AUTH_TOKEN is not configured.")
        return 2
    settings = get_settings()
    try:
        with job_lock(settings, LOCK_NAME), session_scope(_engine()) as s:
            out = refresh_salaries(s, f"cli:{getpass.getuser()}", [c.upper() for c in args.code] or None)
    except JobLocked as exc:
        print(exc)
        return 4
    print(f"Pocket HRMS latest salary | {out.status} | employees {out.records_fetched} | saved {out.records_inserted + out.records_updated}"
          f" | failed {out.partial_skipped}" + (f" | {out.error_kind}" if out.error_kind else ""))
    return 0 if out.status == "SUCCESS" else 1


def cmd_pocket_sync(args: argparse.Namespace) -> int:
    """One Pocket HRMS sync tick (the web app runs it every 10 min itself; Task Scheduler may too): attendance 07:00-22:00 IST,
    employee master every 30 min.
    Exit 0 = ok, 1 = a part failed, 2 = token not configured, 4 = another sync is running."""
    from daily.jobs import JobLocked
    from integrations.pockethrms.autosync import run_scheduled

    if args.date_from or args.date_to:
        return _pocket_refetch(args)
    try:
        r = run_scheduled(get_settings(), _engine(), force_employees=args.employees, force_attendance=args.attendance,
                          actor=f"cli:{getpass.getuser()}" if (args.employees or args.attendance) else "scheduler")
    except JobLocked as exc:
        print(exc)
        return 4
    print("Pocket HRMS sync | " + " | ".join(f"{k.replace('_', ' ')}: {v}" for k, v in r.items()))
    if "not_configured" in r.values():
        return 2
    return 1 if "FAILED" in (r.get("employees"), r.get("attendance")) else 0   # optional P11/P12 parts only warn


def _pocket_refetch(args: argparse.Namespace) -> int:
    """pocket-sync --from D [--to D]: re-fetch punches and day status for past days (exit codes as for a tick)."""
    from datetime import date as _date

    from database.connection import session_scope
    from integrations.pockethrms.refetch import refetch

    try:
        d_from = _date.fromisoformat(args.date_from or args.date_to)
        d_to = _date.fromisoformat(args.date_to or args.date_from)
        with session_scope(_engine()) as s:
            r = refetch(s, get_settings(), d_from, d_to, f"cli:{getpass.getuser()}")
    except ValueError as exc:
        print(exc)
        return 2
    print(f"Pocket HRMS re-fetch {r['from']} to {r['to']} | {r['status']}"
          + (f" | attendance: {r['attendance']} | day status: {r['day_status']} | records: {r['records']}" if "records" in r else "")
          + (f" | {r['error']}" if r.get("error") else ""))
    return {"SUCCESS": 0, "FAILED": 1, "NOT_CONFIGURED": 2, "BUSY": 4}[r["status"]]


def cmd_dq_check(_: argparse.Namespace) -> int:
    """Data-quality checks (ingestion/dq.py): opens, touches and auto-closes issues. Exit 1 when any is open."""
    from database.connection import session_scope
    from ingestion import dq

    with session_scope(_engine()) as s:
        out = dq.run_checks(s)
    print(f"Data issues | open: {out['open']} | new: {out['opened']} | closed by themselves: {out['resolved']}")
    return 1 if out["open"] else 0


def cmd_attendance_retention(args: argparse.Namespace) -> int:
    """Keep only the attendance window (daily/retention.py). Preview unless --confirm; --auto (the 23:30 backup task)
    acts only when jobs.attendance_retention_auto is on. Exit 0 ok, 1 an archive failed, 4 another cleanup is running."""
    from daily import jobs, retention

    settings = get_settings()
    confirm = args.confirm
    if args.auto:
        if not settings.jobs.attendance_retention_auto:
            print("Attendance retention: automatic removal is off (jobs.attendance_retention_auto); nothing done.")
            return 0
        confirm = True
    try:
        r = retention.run(settings, _engine(), confirm=confirm, trigger="SCHEDULED" if args.auto else "CLI",
                          actor="scheduler" if args.auto else f"cli:{getpass.getuser()}")
    except jobs.JobLocked as exc:
        print(exc)
        return 4
    print(f"Attendance kept from {r['keep_from']} (last {settings.jobs.attendance_keep_days} days)." + (
        " Preview only: run again with --confirm to archive / remove." if r["status"] == "PREVIEW" else ""))
    for m in r["days"]:
        extra = m.get("why") or m.get("archive") or m.get("error") or ""
        print(f"  {m['day']}: {m['action']} | rows {m.get('rows', 0):,} | {extra}")
    if not r["days"]:
        print("  nothing older is stored")
    if r["status"] == "PREVIEW":
        print(f"  raw source versions older than that: {r['raw_rows']:,}")
    else:
        print(f"  raw source versions removed: {r['raw_deleted']:,}")
    return 1 if any(m["action"] == "ARCHIVE_FAILED" for m in r["days"]) else 0


def cmd_ingest_prune(_: argparse.Namespace) -> int:
    """Delete raw API versions past their source's retention (ingest.ingest_source.retention_days)."""
    from database.connection import session_scope
    from ingestion import landing

    with session_scope(_engine()) as s:
        out = landing.prune(s)
    print("Raw versions deleted | " + (" | ".join(f"{k}: {v}" for k, v in out.items()) or "none"))
    return 0


def cmd_ai_index(_: argparse.Namespace) -> int:
    """APISIQ: split the policy files into passages and index them (unchanged files are skipped)."""
    from ai import search
    from database.connection import session_scope

    settings = get_settings()
    with session_scope(_engine()) as s:
        out = search.index_policies(s, settings.ai.policy_dir)
    print("Policy index | " + " | ".join(f"{k}: {v}" for k, v in out.items()))
    return 0


def cmd_ai_embed(_: argparse.Namespace) -> int:
    """APISIQ: embed passages without a vector (Ollama /api/embed); clears the outbox jobs. Exit 2 when not configured."""
    from ai import search
    from ai.providers.ollama import Embedder
    from database.connection import session_scope
    from dataplatform import outbox

    ai = get_settings().ai
    if not (ai.ollama_url and ai.ollama_embed_model):
        print("Embeddings are not configured (OLLAMA_URL and AI_OLLAMA_EMBED_MODEL); keyword search is used.")
        return 2
    embedder = Embedder(ai.ollama_embed_model, ai.ollama_url)
    try:
        with session_scope(_engine()) as s:
            jobs = outbox.claim(s, search.EMBED_TOPIC)
            try:
                out = search.embed_pending(s, embedder)
            except Exception as exc:              # noqa: BLE001 - the jobs are retried later
                for j in jobs:
                    outbox.failed(j, str(exc))
                print(f"Embedding failed: {exc}")
                return 1
            for j in jobs:
                outbox.done(j)
    finally:
        embedder.close()
    print(f"Embedded {out['embedded']} passage(s) with {out['model']}")
    return 0


def _apisiq_models(provider: str, model: str | None):
    from ai import gateway
    from ai.providers.ollama import Ollama

    ai = get_settings().ai
    if provider == "ollama":
        if not ai.ollama_url:
            raise SystemExit("OLLAMA_URL is not set.")
        return [Ollama(model or ai.ollama_model, ai.ollama_url)], model or ai.ollama_model
    models = [p for p in gateway.chain(ai, "quick") if p.name == "groq"]
    if not models:
        raise SystemExit("No Groq key is configured.")
    return models, models[0].model


def cmd_ai_eval(args: argparse.Namespace) -> int:
    """APISIQ: ask every active case of a split and score the answers (ai/apisiq.py). Exit 1 below 100% regression."""
    from ai import apisiq, dataquery, prompts
    from ai import tools as fixed_tools
    from core.timeutils import today_ist
    from database.connection import session_scope

    settings = get_settings()
    engine = _engine()
    models, model_name = _apisiq_models(args.provider, args.model)
    system = prompts.system_instruction("quick", "", today_ist(), None, data_access=True, catalog="",
                                        schema=dataquery.schema_text(settings.database.backend))

    def ask(question: str, perms: frozenset[str]):
        return apisiq.ask_agent(models, system, question, perms, fixed=fixed_tools.runner(engine, perms),
                                query=dataquery.runner(settings, engine, perms),
                                describe=dataquery.describer(settings, engine, perms),
                                max_tokens=settings.ai.quick_max_output_tokens)

    def truth(name: str, a: dict, perms: frozenset[str]) -> str:
        return fixed_tools.runner(engine, perms)(name, a)

    with session_scope(engine) as s:
        apisiq.seed_cases(s)
    with session_scope(engine) as s:
        run = apisiq.run_eval(s, ask, args.provider, model_name, args.split, truth)
        print(f"Eval {run.split} | {args.provider} {model_name} | {run.passed}/{run.cases} passed "
              f"({run.score:.0%}) | p95 first {run.p95_first_ms} ms, total {run.p95_total_ms} ms")
        failed = 1 if run.split == "REGRESSION" and run.passed < run.cases else 0
    return failed


def cmd_ai_gate(args: argparse.Namespace) -> int:
    """APISIQ: may the local model take over? Records the decision. Exit 0 passed, 1 not passed."""
    from ai import apisiq
    from database.connection import session_scope

    with session_scope(_engine()) as s:
        gate = apisiq.check_gate(s, args.model, f"cli:{getpass.getuser()}", days=args.days)
        print(f"Gate for {args.model}: {'PASSED' if gate.passed else 'NOT PASSED'}")
        for name, c in gate.detail.items():
            print(f"  {name}: {'ok' if c['ok'] else 'NO'}  " + ", ".join(f"{k}={v}" for k, v in c.items() if k != "ok"))
        return 0 if gate.passed else 1


def cmd_ai_switch(args: argparse.Namespace) -> int:
    """APISIQ: which model answers data questions. --to ollama only after the gate passed; --to groq any time."""
    from ai import apisiq
    from database.connection import session_scope
    from security.audit import record_activity

    actor = f"cli:{getpass.getuser()}"
    try:
        with session_scope(_engine()) as s:
            value = apisiq.switch(s, args.to, args.model, actor)
            record_activity(s, "AI_SWITCH", "SUCCESS", username=actor, detail=value)
    except apisiq.SwitchRefused as exc:
        print(f"Refused: {exc}")
        return 1
    print(f"APISIQ now answers with {value['provider']}" + (f" ({value['model']})" if value.get("model") else ""))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="main.py", description="APIS HR Portal administration")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("check", help="validate configuration, storage and database").set_defaults(func=cmd_check)
    sub.add_parser("init-db", help="apply migrations and sync roles/permissions").set_defaults(func=cmd_init_db)
    sub.add_parser("dq-check", help="data-quality checks: open, touch and auto-close issues").set_defaults(func=cmd_dq_check)
    ar = sub.add_parser("attendance-retention", help="keep only the attendance window (last N days): archive, then remove older days")
    ar.add_argument("--confirm", action="store_true", help="archive / remove (default: preview)")
    ar.add_argument("--auto", action="store_true", help="for the 23:30 task: acts only when attendance_retention_auto is on")
    ar.set_defaults(func=cmd_attendance_retention)
    sub.add_parser("ingest-prune", help="delete raw API versions past their retention").set_defaults(func=cmd_ingest_prune)
    sub.add_parser("ai-index", help="APISIQ: index the HR policy files for search").set_defaults(func=cmd_ai_index)
    sub.add_parser("ai-embed", help="APISIQ: embed indexed passages with the local model (Ollama)").set_defaults(func=cmd_ai_embed)
    ev = sub.add_parser("ai-eval", help="APISIQ: run the evaluation set against Groq or the local model")
    ev.add_argument("--provider", choices=["groq", "ollama"], default="groq")
    ev.add_argument("--model", default=None)
    ev.add_argument("--split", choices=["REGRESSION", "HELD_OUT"], default="REGRESSION")
    ev.set_defaults(func=cmd_ai_eval)
    gt = sub.add_parser("ai-gate", help="APISIQ: check whether the local model may take over (records the decision)")
    gt.add_argument("--model", required=True)
    gt.add_argument("--days", type=int, default=14, help="shadow window in days")
    gt.set_defaults(func=cmd_ai_gate)
    sw = sub.add_parser("ai-switch", help="APISIQ: choose the live model (ollama only after ai-gate passed)")
    sw.add_argument("--to", choices=["groq", "ollama"], required=True)
    sw.add_argument("--model", default=None)
    sw.set_defaults(func=cmd_ai_switch)
    ps = sub.add_parser("pocket-sync", help="Pocket HRMS sync tick (the web app runs it every 10 min): attendance by day, employee master every 30 min")
    ps.add_argument("--employees", action="store_true", help="sync the employee master now, even if synced recently")
    ps.add_argument("--attendance", action="store_true", help="sync attendance now, even outside 07:00-22:00 IST")
    ps.add_argument("--from", dest="date_from", help="re-fetch punches and day status from this date (YYYY-MM-DD) instead of a tick")
    ps.add_argument("--to", dest="date_to", help="... up to this date (default: the --from date)")
    ps.set_defaults(func=cmd_pocket_sync)

    psal = sub.add_parser("pocket-salary", help="fetch the latest processed salary from Pocket HRMS (monthly; counts only printed)")
    psal.add_argument("--code", action="append", default=[], help="only this employee code (repeatable)")
    psal.set_defaults(func=cmd_pocket_salary)

    cu = sub.add_parser("create-user", help="create a local user")
    cu.add_argument("--username", required=True)
    cu.add_argument("--display-name")
    cu.add_argument("--email")
    cu.add_argument("--role", action="append", help="default ADMIN - the application has one user (HR) who does everything")
    cu.add_argument("--department", action="append", help="department code scope (repeatable)")
    cu.add_argument("--password-env", help="read the password from this environment variable instead of prompting")
    cu.add_argument("--allow-weak-password", action="store_true",
                    help="accept a password that fails the password policy (the owner's explicit choice; shown as a warning)")
    cu.set_defaults(func=cmd_create_user)

    sp = sub.add_parser("set-password", help="reset a user's password (also unlocks the account)")
    sp.add_argument("--username", required=True)
    sp.add_argument("--password-env", help="read the password from this environment variable instead of prompting")
    sp.add_argument("--allow-weak-password", action="store_true", help="accept a password that fails the password policy")
    sp.set_defaults(func=cmd_set_password)
    ul = sub.add_parser("unlock-user", help="clear a lock-out after too many wrong passwords")
    ul.add_argument("--username", required=True)
    ul.set_defaults(func=cmd_unlock_user)
    sub.add_parser("list-users", help="list users and whether they are locked").set_defaults(func=cmd_list_users)

    serve = sub.add_parser("serve", help="start the API server (serves frontend/dist when built)")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.add_argument("--reload", action="store_true", help="development auto-reload")
    serve.add_argument("--demo", action="store_true", help="use the synthetic demo database (storage/demo)")
    serve.set_defaults(func=cmd_serve)

    up = sub.add_parser("upload", help="process one day's Pocket HRMS Attendance Summary and/or Permission Report and email the reports")
    up.add_argument("files", nargs="*", help="Pocket HRMS AttendanceSummary and/or PermissionReport (.xlsx/.csv)")
    up.add_argument("--master", help="employee master / routing workbook to import first (optional)")
    up.add_argument("--send", choices=["auto", "manual"], help="auto = send the emails now; manual = wait for approval "
                                                                "(default: Settings)")
    up.add_argument("--replace", action="store_true", help="replace an existing upload for the same date")
    up.set_defaults(func=cmd_upload)

    g = sub.add_parser("gmail-auth", help="connect the Gmail API once (sign in as the sender mailbox)")
    g.add_argument("--port", type=int, default=8765, help="local port for Google's redirect (default 8765)")
    g.add_argument("--client-json", help="OAuth client JSON downloaded from Google Cloud (instead of .env values)")
    g.add_argument("--login-hint", help="sender mailbox address, pre-filled on Google's sign-in page")
    g.add_argument("--no-browser", action="store_true", help="only print the sign-in address")
    g.add_argument("--timeout", type=int, default=600, help="seconds to wait for the sign-in (default 600)")
    g.set_defaults(func=cmd_gmail_auth)

    rd = sub.add_parser("run-daily", help="the 09:30 job: yesterday's files from the inbox -> emails (Task Scheduler)")
    rd.add_argument("--date", help="report date YYYY-MM-DD (default: yesterday, IST)")
    rd.add_argument("--inbox", help="folder with the day's Pocket HRMS files (default: jobs.inbox_dir)")
    rd.add_argument("--send", choices=["auto", "manual"], help="default: Settings (preview mode -> manual)")
    rd.add_argument("--manual", action="store_true", help="record as a manual run instead of SCHEDULED")
    rd.set_defaults(func=cmd_run_daily)

    bk = sub.add_parser("backup", help="database backup (SQLite online backup or PostgreSQL pg_dump; checked; old copies pruned)")
    bk.add_argument("--manual", action="store_true")
    bk.set_defaults(func=cmd_backup)
    rs = sub.add_parser("restore", help="put a backup back as the database (newest backup unless --file; dry run unless --yes)")
    rs.add_argument("--file", help="backup file (default: newest in the backups folder)")
    rs.add_argument("--yes", action="store_true", help="really restore (stop the app and scheduled tasks first)")
    rs.set_defaults(func=cmd_restore)

    dp = sub.add_parser("db-profile", help="list what in a SQLite file PostgreSQL would reject (read-only)")
    dp.add_argument("--sqlite", required=True, help="SQLite file (opened read-only)")
    dp.add_argument("--json", help="also write the report to this file")
    dp.set_defaults(func=cmd_db_profile)
    dc = sub.add_parser("db-copy", help="copy a SQLite file into the PostgreSQL profile and verify (dry run unless --yes)")
    dc.add_argument("--sqlite", required=True, help="SQLite file, ideally a backup (only read; a snapshot is used)")
    dc.add_argument("--quarantine", action="store_true", help="set rows PostgreSQL would reject aside instead of stopping")
    dc.add_argument("--yes", action="store_true", help="really copy (empties the PostgreSQL database first)")
    dc.set_defaults(func=cmd_db_copy)
    db = sub.add_parser("db-copy-back", help="copy the PostgreSQL database into a NEW SQLite file and verify (rollback)")
    db.add_argument("--to", required=True, help="new SQLite file (must not exist)")
    db.add_argument("--yes", action="store_true")
    db.set_defaults(func=cmd_db_copy_back)

    mo = sub.add_parser("monthly", help="month-end reports + archive (default: previous month)")
    mo.add_argument("--month", help="YYYY-MM (default: previous month)")
    mo.add_argument("--send", choices=["auto", "manual"])
    mo.add_argument("--manual", action="store_true")
    mo.set_defaults(func=cmd_monthly)

    ps = sub.add_parser("payslips", help="Module 4: email payslips of a LOCKED payroll run to employees (unsent only)")
    ps.add_argument("--month", help="YYYY-MM (default: the latest locked run)")
    ps.set_defaults(func=cmd_payslips)

    srd = sub.add_parser("sales-run-daily", help="Field Sales (Bizom): yesterday's files from the Field Sales inbox -> emails")
    srd.add_argument("--date", help="report date YYYY-MM-DD (default: yesterday, IST)")
    srd.add_argument("--send", action="store_true", help="send now (default: Settings > auto send)")
    srd.add_argument("--manual", action="store_true")
    srd.add_argument("--fetch-bizom", action="store_true",
                     help="first download yesterday's 3 Bizom reports into the inbox (Selenium; needs BIZOM_USERNAME/PASSWORD)")
    srd.set_defaults(func=cmd_sales_run_daily)
    sfb = sub.add_parser("sales-fetch-bizom", help="Field Sales (Bizom): download yesterday's 20447 / 4218 / 6472 into the inbox")
    sfb.add_argument("--show-browser", action="store_true", help="show Chrome instead of running it headless")
    sfb.set_defaults(func=cmd_sales_fetch_bizom)
    smo = sub.add_parser("sales-monthly", help="Field Sales (Bizom) month-end emails (default: previous month)")
    smo.add_argument("--month", help="YYYY-MM (default: previous month)")
    smo.add_argument("--manual", action="store_true")
    smo.set_defaults(func=cmd_sales_monthly)

    sph = sub.add_parser("sales-photos", help="Field Sales (Bizom): check waiting attendance selfies (download, fingerprint, check)")
    sph.add_argument("--batch", type=int, default=1000, help="photos per batch (default 1000)")
    sph.add_argument("--all", action="store_true", help="keep going until no photo is waiting")
    sph.add_argument("--recount", action="store_true", help="look again at selfies flagged 'no face' / 'too dark or blurry'")
    sph.set_defaults(func=cmd_sales_photos)

    sbf = sub.add_parser("sales-backfill", help="Field Sales (Bizom): load a folder of past exports as training data (no emails)")
    sbf.add_argument("folder", help="folder with the Bizom exports (sub-folders included)")
    sbf.add_argument("--replace", action="store_true", help="also recount days that are already loaded")
    sbf.set_defaults(func=cmd_sales_backfill)

    cl = sub.add_parser("cleanup", help="remove a month's daily rows after its archive and a later backup are verified")
    cl.add_argument("--month", required=True, help="YYYY-MM")
    cl.add_argument("--confirm", action="store_true", help="actually delete (without it: only check and preview)")
    cl.set_defaults(func=cmd_cleanup)

    w = sub.add_parser("watch", help="watch a folder and process each attendance file dropped there")
    w.add_argument("folder")
    w.add_argument("--interval", type=int, default=30, help="seconds between checks (default 30)")
    w.add_argument("--once", action="store_true", help="check once and exit (for Task Scheduler)")
    w.set_defaults(func=cmd_watch)

    mon = sub.add_parser("monitor", help="operational checks: web, database, backup age, disk, jobs, sign-ins, errors, deployment")
    mon.add_argument("--alert", action="store_true", help="email HR-IT when something is not OK (deduplicated)")
    mon.add_argument("--no-web", action="store_true", help="skip the HTTP check of the running web app")
    mon.add_argument("--url", help="health URL to check (default: http://<api.host>:<api.port>/api/health)")
    mon.add_argument("--json", action="store_true", help="print the results as JSON")
    mon.set_defaults(func=cmd_monitor)

    demo = sub.add_parser("demo", help="build a SYNTHETIC demo database in storage/demo (never touches real data)")
    demo.add_argument("--days", type=int, default=10)
    demo.set_defaults(func=cmd_demo, demo=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "demo", False):
        import os

        from demo.builder import demo_env

        os.environ.update(demo_env())       # must happen before settings are first loaded
        get_settings.cache_clear()
    try:
        configure_logging(get_settings())
        return args.func(args)
    except AppError as exc:
        print(f"Error: {exc}")
        return 1
    except ValueError as exc:
        print(f"Error: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
