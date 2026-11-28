"""Automated background sync for Pocket HRMS (runs every 2 minutes)."""

from __future__ import annotations

import logging
import os
import threading
from datetime import timedelta

from sqlalchemy.orm import Session

from core.timeutils import today_ist
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.sync import sync_attendance, sync_employees

log = logging.getLogger(__name__)

_sync_lock = threading.Lock()
_worker_thread: threading.Thread | None = None
_stop_event = threading.Event()


def run_pocket_hrms_auto_sync(engine) -> bool:
    """Execute one synchronization cycle for employees and recent attendance."""
    auth = AuthenticationManager()
    if not auth.is_configured:
        log.debug("Auto-sync skipped: POCKET_HRMS_AUTH_TOKEN is not configured")
        return False

    if not _sync_lock.acquire(blocking=False):
        log.info("Auto-sync tick skipped: synchronization already in progress")
        return False

    try:
        today = today_ist()
        yesterday = today - timedelta(days=1)
        with Session(engine) as session:
            try:
                emp_outcome = sync_employees(session, actor="auto_sync")
                session.commit()
                log.info(
                    "Auto-sync employee master: status=%s fetched=%d inserted=%d updated=%d",
                    emp_outcome.status,
                    emp_outcome.records_fetched,
                    emp_outcome.records_inserted,
                    emp_outcome.records_updated,
                )
            except Exception as e:
                session.rollback()
                log.warning("Auto-sync employee master failed: %s", e)

            try:
                att_outcome = sync_attendance(session, from_date=yesterday, to_date=today, actor="auto_sync")
                session.commit()
                log.info(
                    "Auto-sync attendance (%s to %s): status=%s fetched=%d inserted=%d updated=%d",
                    yesterday,
                    today,
                    att_outcome.status,
                    att_outcome.records_fetched,
                    att_outcome.records_inserted,
                    att_outcome.records_updated,
                )
            except Exception as e:
                session.rollback()
                log.warning("Auto-sync attendance failed: %s", e)
        return True
    finally:
        _sync_lock.release()


def start_auto_sync_worker(engine, interval_seconds: int = 120) -> None:
    """Start the daemon background thread that syncs every interval_seconds (default 120s / 2 min)."""
    global _worker_thread
    if os.environ.get("PYTEST_CURRENT_TEST"):
        # Never run background thread during unit/integration tests
        return

    if _worker_thread is not None and _worker_thread.is_alive():
        return

    _stop_event.clear()

    def _loop():
        log.info("Pocket HRMS auto-sync worker started (interval: %d seconds)", interval_seconds)
        # Run first sync 10 seconds after start so app finishes boot
        if _stop_event.wait(10):
            return
        while not _stop_event.is_set():
            try:
                run_pocket_hrms_auto_sync(engine)
            except Exception as e:
                log.error("Unexpected error in Pocket HRMS auto-sync worker: %s", e)
            if _stop_event.wait(interval_seconds):
                break
        log.info("Pocket HRMS auto-sync worker stopped")

    _worker_thread = threading.Thread(target=_loop, daemon=True, name="pocket-hrms-autosync")
    _worker_thread.start()


def stop_auto_sync_worker() -> None:
    """Signal the background worker to stop."""
    _stop_event.set()
