"""Re-fetch past days from Pocket HRMS (punches and day status) so a day is judged on its final data.

The 10-minute sync only takes yesterday and today. A day whose last fetch ran before it ended (a weekend, a stopped
server, a leave approved later) keeps an unfinished copy: punches missing, "Absent" where the person came in. Three
callers close that gap:
  * the scheduled sync, once a day, re-fetches the CATCH_UP_DAYS before yesterday (autosync.run_scheduled);
  * API mode re-fetches the day itself before it builds it, and on request before it compares it;
  * `main.py pocket-sync --from D --to D` for any range.
The Pocket HRMS sync lock is shared, so this never runs alongside another sync.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from core.config import Settings
from integrations.pockethrms.auth import AuthenticationManager
from integrations.pockethrms.daysync import sync_day_status
from integrations.pockethrms.sync import sync_attendance

MAX_DAYS = 93          # the same limit as HR's day-status sync


def fetch_range(session: Session, d_from: date, d_to: date, actor: str) -> dict:
    """Punches, then day status, for [d_from, d_to]. The caller holds the sync lock."""
    att = sync_attendance(session, d_from, d_to, actor)
    day = sync_day_status(session, d_from, d_to, actor) if att.status == "SUCCESS" else None
    ok = att.status == "SUCCESS" and day is not None and day.status == "SUCCESS"
    return {"status": "SUCCESS" if ok else "FAILED", "from": d_from.isoformat(), "to": d_to.isoformat(),
            "attendance": att.status, "day_status": day.status if day else "skipped",
            "records": att.records_fetched + (day.records_fetched if day else 0),
            "error": None if ok else (att.error_message if att.status != "SUCCESS" else (day.error_message if day else None))}


def refetch(session: Session, settings: Settings, d_from: date, d_to: date, actor: str) -> dict:
    """Take the sync lock and re-fetch [d_from, d_to]. Never raises for an expected condition: the answer's status is
    SUCCESS, FAILED, BUSY (another sync is running) or NOT_CONFIGURED (no Pocket HRMS token)."""
    from daily.jobs import JobLocked, job_lock
    from integrations.pockethrms.autosync import LOCK_NAME

    if d_to < d_from:
        raise ValueError("The end date is before the start date.")
    if (d_to - d_from).days >= MAX_DAYS:
        raise ValueError(f"Choose at most {MAX_DAYS} days at a time.")
    base = {"from": d_from.isoformat(), "to": d_to.isoformat()}
    if not AuthenticationManager().is_configured:
        return {**base, "status": "NOT_CONFIGURED"}
    try:
        with job_lock(settings, LOCK_NAME):
            return fetch_range(session, d_from, d_to, actor)
    except JobLocked:
        return {**base, "status": "BUSY"}
