"""Timezone helpers. Storage is UTC; display and business dates are IST (PRD: Asia/Kolkata)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_ist() -> datetime:
    return datetime.now(IST)


def today_ist() -> date:
    return now_ist().date()


def ensure_utc(value: datetime | None) -> datetime | None:
    """Normalise a datetime to aware UTC. Naive values are assumed to already be UTC
    (this is how SQLite returns values written by this application)."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def to_ist(value: datetime | None) -> datetime | None:
    utc = ensure_utc(value)
    return utc.astimezone(IST) if utc else None


def punch_timestamps(day, in_hhmm: str | None, out_hhmm: str | None) -> tuple[datetime | None, datetime | None]:
    """Full UTC timestamps for a day's IST clock times ("HH:MM"). An out time earlier than the in time belongs to the
    next day (night shift). A missing or unreadable time gives None. Blueprint 6.1: punches are full timestamps."""
    from datetime import time as _time, timedelta as _td

    def at(hhmm: str | None) -> datetime | None:
        try:
            hh, mm = (int(x) for x in (hhmm or "").split(":")[:2])
            return datetime.combine(day, _time(hh, mm), tzinfo=IST)
        except (ValueError, TypeError):
            return None

    start, end = at(in_hhmm), at(out_hhmm)
    if start and end and end < start:
        end += _td(days=1)
    return (start.astimezone(timezone.utc) if start else None), (end.astimezone(timezone.utc) if end else None)
