"""Pocket HRMS auto-sync inside the web app: one background thread runs the scheduled tick (autosync.run_scheduled)
every jobs.pocket_sync_minutes (10 by default), so live data keeps flowing even when no Windows task is set up.

* Started only by `main.py serve` (never by tests or the demo), and only when the Pocket HRMS token is configured.
* Shares the "pocket_sync" lock with the Task Scheduler job and HR's "Sync now" buttons: a tick that finds the lock
  taken is skipped, never run twice.
* A failing tick is logged (sync failures are also recorded in pocket_sync_run, shown on the Command Centre) and the
  loop carries on; it stops with the process.
"""

from __future__ import annotations

import logging
import threading

from core.config import Settings
from integrations.pockethrms.auth import AuthenticationManager

log = logging.getLogger(__name__)
FIRST_RUN_DELAY_S = 45          # let the web app finish starting first
_started: "SyncLoop | None" = None


class SyncLoop(threading.Thread):
    def __init__(self, settings: Settings, engine, minutes: int, tick=None):
        super().__init__(name="pocket-hrms-auto-sync", daemon=True)
        self.settings, self.engine, self.minutes = settings, engine, minutes
        self.stop_event = threading.Event()
        self.ticks = 0
        self._tick = tick

    def tick(self) -> dict | str:
        from daily.jobs import JobLocked
        from integrations.pockethrms.autosync import run_scheduled

        try:
            return (self._tick or run_scheduled)(self.settings, self.engine, actor="auto-sync")
        except JobLocked:
            log.info("pocket hrms auto-sync skipped: another sync is running")
            return "locked"
        except Exception as exc:  # noqa: BLE001 - boundary of a background job; the loop must survive
            log.error("pocket hrms auto-sync tick failed", extra={"error": type(exc).__name__})
            return "error"
        finally:
            self.ticks += 1

    def run(self) -> None:
        if self.stop_event.wait(FIRST_RUN_DELAY_S):
            return
        while not self.stop_event.is_set():
            self.tick()
            self.stop_event.wait(self.minutes * 60)

    def stop(self) -> None:
        self.stop_event.set()


def start(settings: Settings, engine) -> SyncLoop | None:
    """Start the loop once per process. None when switched off or when the Pocket HRMS token is not configured."""
    global _started
    minutes = settings.jobs.pocket_sync_minutes
    if not minutes or not AuthenticationManager().is_configured:
        return None
    if _started is None or not _started.is_alive():
        _started = SyncLoop(settings, engine, minutes)
        _started.start()
        log.info("pocket hrms auto-sync started", extra={"every_minutes": minutes})
    return _started


def interval_minutes(settings: Settings) -> int | None:
    """The in-app interval when it applies to this process's configuration (for the Command Centre's "next sync")."""
    return settings.jobs.pocket_sync_minutes or None
