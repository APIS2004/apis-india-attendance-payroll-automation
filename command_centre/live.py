"""Live view of today straight from the Pocket HRMS APIs (no uploaded file), refreshed by the 10-minute auto-sync.

Sources, all synced by integrations/pockethrms:
  people        Employee Master API (pocket_employee): who is expected - active, in the chosen categories
  punches       Attendance API (pocket_attendance): first / last punch of the day
  day status    Get Attendance API (pocket_day_status): applications (leave, on duty), week off / holiday, reporting manager
Each person lands in exactly one state:
  in_office   punched in, no punch out yet        left        punched in and out
  on_duty     on-duty application (OD ...)         leave       any other leave application (PL, SL, COFF ...)
  off         week off or holiday, no punch        not_in      none of the above (yet)
Late = first punch after the latest allowed punch-in (Settings, rules.flexi_until), the same rule as Module 1.
Read-only. People events (joiners, leavers, notice, anniversaries, holidays) come from the same synced tables.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.timeutils import ensure_utc
from database.models.staff import PocketAttendance, PocketDayStatus, PocketEmployee, PocketHoliday, PocketSyncRun
from workforce.service import norm_code

SOURCE = "Pocket HRMS APIs (Employee Master, Attendance, Get Attendance)"
STATES = ("in_office", "left", "on_duty", "leave", "off", "not_in")
STATE_LABEL = {"in_office": "In office now", "left": "Came and left", "on_duty": "On duty", "leave": "On leave",
               "off": "Week off / holiday", "not_in": "Not punched in"}
DEFAULT_CATEGORIES = ("Head Office", "Plant")
# Half-hour arrival bins from 08:00 to 12:00, open-ended either side: label, from (minutes), to (minutes, exclusive).
ARRIVAL_BUCKETS = (("Before 08:00", 0, 8 * 60),
                   *((f"{m // 60:02d}:{m % 60:02d}", m, m + 30) for m in range(8 * 60, 12 * 60, 30)),
                   ("After 12:00", 12 * 60, 24 * 60))
BUCKET_LABELS = tuple(b[0] for b in ARRIVAL_BUCKETS)
GROUPS = {"location": "Location", "department": "Department", "manager": "Reporting manager", "category": "Category"}


def _minutes(hhmm: str | None) -> int | None:
    try:
        h, m = (hhmm or "").split(":")[:2]
        return int(h) * 60 + int(m)
    except ValueError:
        return None


def _state(att: PocketAttendance | None, ds: PocketDayStatus | None) -> str:
    if att is not None and att.in_time:
        return "left" if att.out_time else "in_office"
    if ds is not None:
        apply = (ds.apply_type or "").strip().upper()
        if apply.startswith("OD"):
            return "on_duty"
        if apply and apply != "AR":                                  # AR = attendance regularisation, not an absence
            return "leave"
        st = (ds.status or "").lower()
        if "week off" in st or "holiday" in st:
            return "off"
    return "not_in"


def latest_day(s: Session, today: date) -> date | None:
    """Today when Pocket HRMS has sent any punch or day status for it, else the latest day it has."""
    has_today = s.scalar(select(func.count()).select_from(PocketAttendance).where(PocketAttendance.attendance_date == today)) or \
        s.scalar(select(func.count()).select_from(PocketDayStatus).where(PocketDayStatus.attendance_date == today))
    if has_today:
        return today
    return s.scalar(select(func.max(PocketAttendance.attendance_date)).where(PocketAttendance.attendance_date <= today))


def _people(s: Session, day: date, categories: tuple[str, ...] | None):
    emps = [e for e in s.scalars(select(PocketEmployee).where(PocketEmployee.is_active.is_(True), PocketEmployee.missing_since.is_(None)))
            if (categories is None or (e.category or "") in categories)
            and (e.date_of_joining is None or e.date_of_joining <= day)]
    att = {norm_code(a.employee_code): a for a in s.scalars(select(PocketAttendance).where(PocketAttendance.attendance_date == day))}
    ds = {norm_code(d.employee_code): d for d in s.scalars(select(PocketDayStatus).where(PocketDayStatus.attendance_date == day))}
    for e in emps:
        code = norm_code(e.code)
        yield e, att.get(code), ds.get(code)


def _last_sync(s: Session, kind: str) -> str | None:
    t = s.scalar(select(PocketSyncRun.finished_at).where(PocketSyncRun.sync_type == kind, PocketSyncRun.status == "SUCCESS")
                 .order_by(PocketSyncRun.id.desc()))
    return ensure_utc(t).isoformat() if t else None


def live_today(s: Session, today: date, flexi_until: str, categories: tuple[str, ...] | None = DEFAULT_CATEGORIES,
               group: str = "location", every_minutes: int | None = None) -> dict:
    day = latest_day(s, today)
    out: dict = {"source": SOURCE, "today": today.isoformat(), "date": day.isoformat() if day else None, "is_today": day == today,
                 "categories": list(categories) if categories else None, "group": group, "every_minutes": every_minutes,
                 "synced": {"attendance": _last_sync(s, "ATTENDANCE"), "day_status": _last_sync(s, "DAY_STATUS"),
                            "employees": _last_sync(s, "EMPLOYEES")},
                 "available_categories": sorted({c for (c,) in s.execute(select(PocketEmployee.category).distinct()) if c})}
    if day is None:
        return {**out, "expected": 0, "counts": {k: 0 for k in STATES}, "late": 0, "arrivals": [], "groups": [], "labels": STATE_LABEL}
    late_limit = _minutes(flexi_until) or 11 * 60
    counts: Counter = Counter()
    arrivals: Counter = Counter()
    late = 0
    first_in: list[int] = []
    groups: dict[str, Counter] = defaultdict(Counter)
    for e, a, d in _people(s, day, categories):
        st = _state(a, d)
        counts[st] += 1
        key = {"location": e.location, "department": e.department, "category": e.category,
               "manager": d.reporting_manager_name if d else None}.get(group) or "Not set"
        g = groups[key]
        g["expected"] += 1
        g[st] += 1
        m = _minutes(a.in_time) if a is not None else None
        if m is not None:
            first_in.append(m)
            for label, lo, hi in ARRIVAL_BUCKETS:
                if lo <= m < hi:
                    arrivals[label] += 1
            if m > late_limit:
                late += 1
                g["late"] += 1
    expected = sum(counts.values())
    working = expected - counts["off"]
    arrived = counts["in_office"] + counts["left"]
    rows = []
    for name, g in groups.items():
        w = g["expected"] - g["off"]
        present = g["in_office"] + g["left"] + g["on_duty"]
        rows.append({"name": name, "expected": g["expected"], "arrived": g["in_office"] + g["left"], "in_office": g["in_office"],
                     "on_duty": g["on_duty"], "leave": g["leave"], "not_in": g["not_in"], "late": g["late"],
                     "present_pct": round(100 * present / w, 1) if w else None})
    rows.sort(key=lambda r: (r["present_pct"] is None, r["present_pct"] if r["present_pct"] is not None else 0, r["name"]))
    first_in.sort()
    return {**out, "expected": expected, "counts": {k: counts.get(k, 0) for k in STATES}, "labels": STATE_LABEL,
            "present_pct": round(100 * (arrived + counts["on_duty"]) / working, 1) if working else None,
            "late": late, "late_after": flexi_until,
            "median_in": f"{first_in[len(first_in) // 2] // 60:02d}:{first_in[len(first_in) // 2] % 60:02d}" if first_in else None,
            "arrivals": [{"label": label, "from": f"{lo // 60:02d}:{lo % 60:02d}", "count": arrivals.get(label, 0), "late": lo >= late_limit}
                         for label, lo, _ in ARRIVAL_BUCKETS],
            "groups": rows}


def live_people(s: Session, today: date, flexi_until: str, state: str = "", categories: tuple[str, ...] | None = DEFAULT_CATEGORIES,
                group: str = "", name: str = "", late: bool = False, arrived: str = "") -> dict:
    day = latest_day(s, today)
    window = next(((lo, hi) for label, lo, hi in ARRIVAL_BUCKETS if label == arrived), None)
    rows = []
    if day is not None:
        late_limit = _minutes(flexi_until) or 11 * 60
        for e, a, d in _people(s, day, categories):
            st = _state(a, d)
            if state and st != state:
                continue
            m = _minutes(a.in_time) if a is not None else None
            if late and not (m is not None and m > late_limit):
                continue
            if window and not (m is not None and window[0] <= m < window[1]):
                continue
            if group:
                key = {"location": e.location, "department": e.department, "category": e.category,
                       "manager": d.reporting_manager_name if d else None}.get(group) or "Not set"
                if key != name:
                    continue
            rows.append({"code": e.code, "name": e.name, "department": e.department, "hod": e.hod_name, "location": e.location,
                         "status": STATE_LABEL[st], "in": a.in_time if a else None, "out": a.out_time if a else None,
                         "manager": d.reporting_manager_name if d else None, "application": d.apply_type if d else None})
    rows.sort(key=lambda r: (r["in"] or "99:99", r["code"]))
    return {"source": SOURCE, "date": day.isoformat() if day else None, "total": len(rows), "rows": rows}


def _anniversary(doj: date, today: date) -> date:
    try:
        return doj.replace(year=today.year)
    except ValueError:                                               # 29-Feb joiners: 28-Feb in other years
        return date(today.year, 2, 28)


def people_events(s: Session, today: date, days: int = 30) -> dict:
    """Joiners, leavers, people serving notice, work anniversaries in the next 7 days and the next holidays."""
    since = today - timedelta(days=days)
    emps = list(s.scalars(select(PocketEmployee)))
    active = [e for e in emps if e.is_active and e.missing_since is None]

    def card(e: PocketEmployee, when: date | None, extra: dict | None = None) -> dict:
        return {"code": e.code, "name": e.name, "department": e.department, "designation": e.designation, "location": e.location,
                "category": e.category, "date": when.isoformat() if when else None, **(extra or {})}

    joiners = sorted((card(e, e.date_of_joining) for e in active if e.date_of_joining and since <= e.date_of_joining <= today),
                     key=lambda r: r["date"], reverse=True)
    leavers = sorted((card(e, e.last_working_date) for e in emps if e.last_working_date and since <= e.last_working_date <= today),
                     key=lambda r: r["date"], reverse=True)
    notice = sorted((card(e, e.resignation_date, {"last_day": e.last_working_date.isoformat() if e.last_working_date else None})
                     for e in active if e.resignation_date and (e.last_working_date is None or e.last_working_date >= today)),
                    key=lambda r: r["last_day"] or "9999")
    week = today + timedelta(days=7)
    anniv = []
    for e in active:
        if e.date_of_joining and e.date_of_joining.year < today.year:
            d = _anniversary(e.date_of_joining, today)
            if today <= d <= week:
                anniv.append(card(e, d, {"years": today.year - e.date_of_joining.year}))
    anniv.sort(key=lambda r: (r["date"], -r["years"]))
    hol: dict[date, dict] = {}
    for h in s.scalars(select(PocketHoliday).where(PocketHoliday.holiday_date >= today, PocketHoliday.missing_since.is_(None))
                       .order_by(PocketHoliday.holiday_date)):
        x = hol.setdefault(h.holiday_date, {"date": h.holiday_date.isoformat(), "name": h.name, "locations": set(), "optional": h.is_optional})
        x["locations"].add(h.location)
    holidays = [{**v, "locations": sorted(v["locations"]), "days_away": (d - today).days} for d, v in sorted(hol.items())[:4]]
    return {"source": "Pocket HRMS Employee Master and Get Holidays APIs", "today": today.isoformat(), "window_days": days,
            "joiners": joiners, "leavers": leavers, "notice": notice, "anniversaries": anniv, "holidays": holidays,
            "synced": _last_sync(s, "EMPLOYEES")}


def parse_categories(raw: str | None) -> tuple[str, ...] | None:
    """"" = the default (Head Office and Plant); "all" = everyone; else a comma-separated list."""
    if raw is None or raw == "":
        return DEFAULT_CATEGORIES
    if raw.strip().lower() == "all":
        return None
    return tuple(c.strip() for c in raw.split(",") if c.strip())

