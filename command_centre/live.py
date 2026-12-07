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

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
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
HEAD_OFFICE = "Head Office"
DEFAULT_CATEGORIES = (HEAD_OFFICE, "Plant")
# Half-hour arrival bins from 08:00 to 12:00, open-ended either side: label, from (minutes), to (minutes, exclusive).
ARRIVAL_BUCKETS = (("Before 08:00", 0, 8 * 60),
                   *((f"{m // 60:02d}:{m % 60:02d}", m, m + 30) for m in range(8 * 60, 12 * 60, 30)),
                   ("After 12:00", 12 * 60, 24 * 60))
BUCKET_LABELS = tuple(b[0] for b in ARRIVAL_BUCKETS)
GROUPS = {"location": "Location", "department": "Department", "manager": "Reporting manager", "category": "Category"}


@dataclass(frozen=True)
class Scope:
    """Who the Pocket HRMS views cover: everyone in `categories` (None = every category) plus the named employee codes.
    The named codes are Sales people who sit in the Head Office and mark attendance in Pocket HRMS (the rest of Sales is
    Bizom): they count as Head Office wherever Head Office is counted."""
    categories: tuple[str, ...] | None = DEFAULT_CATEGORIES
    codes: frozenset[str] = field(default_factory=frozenset)
    at_head_office: frozenset[str] = field(default_factory=frozenset)   # always seen as Head Office, whoever is in scope

    def includes(self, e: PocketEmployee) -> bool:
        return self.categories is None or (e.category or "") in self.categories or norm_code(e.code) in self.codes


def as_scope(value: "Scope | tuple[str, ...] | None") -> Scope:
    return value if isinstance(value, Scope) else Scope(value)


def parse_scope(raw: str | None, pocket_sales_codes: list[str] | tuple[str, ...] = ()) -> Scope:
    """"" = Head Office and Plant (the default); "pocket_sales" = only the Sales people at the Head Office; "all" =
    everyone; else a comma-separated list of categories. Those Sales people come with "Head Office" wherever it is named."""
    codes = frozenset(norm_code(c) for c in pocket_sales_codes if c)
    if raw is None or raw == "":
        return Scope(DEFAULT_CATEGORIES, codes, codes)
    if raw.strip().lower() == "pocket_sales":
        return Scope((), codes, codes)
    if raw.strip().lower() == "all":
        return Scope(None, codes, codes)
    cats = tuple(c.strip() for c in raw.split(",") if c.strip())
    return Scope(cats, codes if HEAD_OFFICE in cats else frozenset(), codes)


def labels_for(day: date | None, today: date) -> dict[str, str]:
    """On a finished day nobody is still "not punched in yet": they were absent."""
    return STATE_LABEL if day is None or day >= today else {**STATE_LABEL, "not_in": "Absent", "in_office": "In, no punch out"}


NOT_SET = "Not set"


def _key(e: PocketEmployee, d: PocketDayStatus | None, group: str) -> str:
    v = {"location": e.location, "department": e.department, "category": e.category,
         "manager": d.reporting_manager_name if d else None}.get(group)
    v = (v or "").strip()
    return NOT_SET if v in ("", "0") else v


# Location spellings in Pocket HRMS that are verified to be one place but differ by more than case, spaces or punctuation.
# Keys and values are canon() forms. Only the grouping changes: the stored source value is never rewritten, and the
# Action inbox keeps listing the variant so HR can correct it in Pocket HRMS. Add a pair only once HR confirms it.
LOCATION_ALIASES: dict[str, str] = {
    "SAHAANPUR": "SAHARANPUR",       # Live master, Dec 2026: 4 people as SAHAANPUR, 5 as SAHARANPUR (same plant town)
}


def canon(name: str | None) -> str:
    """Pocket HRMS spells some names more than one way (TAMILNADU / Tamil Nadu, Arun Mishra / ARUN MISHRA): compared
    without case, spaces or punctuation they are one group. Known location misspellings map to their correct form."""
    c = re.sub(r"[^A-Z0-9]", "", (name or "").upper())
    return LOCATION_ALIASES.get(c, c)


def fold_counter(c: Counter) -> Counter:
    """Counts by name with spelling variants added together under the most used spelling."""
    out: dict[str, Counter] = {}
    for k, v in c.most_common():
        out.setdefault(canon(k) or k, Counter())[k] += v
    return Counter({max(v, key=lambda n: (v[n], n)): sum(v.values()) for v in out.values()})


def merge_spellings(groups: dict) -> dict:
    """Groups keyed by name -> the same groups with spelling variants folded together under the most used spelling.
    Values are Counters (or dicts of Counters, e.g. per day), added together."""
    by: dict[str, list[str]] = defaultdict(list)
    for name in groups:
        by[canon(name) or name].append(name)

    def size(v) -> int:
        return v["expected"] if isinstance(v, Counter) else sum(c["expected"] for c in v.values())

    out = {}
    for names in by.values():
        names.sort(key=lambda n: (-size(groups[n]), n))
        first = groups[names[0]]
        for other in names[1:]:
            o = groups[other]
            if isinstance(first, Counter):
                first.update(o)
            else:
                for k, c in o.items():
                    first[k].update(c)
        out[names[0]] = first
    return out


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


class AtHeadOffice:
    """A Sales person who sits in the Head Office, seen as Head Office: category "Head Office" and the main Head Office
    location. Read-only wrapper: the synced employee record itself is never changed."""

    def __init__(self, e: PocketEmployee, location: str | None):
        self._e, self.category, self.location = e, HEAD_OFFICE, location or e.location

    def __getattr__(self, name):
        return getattr(self._e, name)


def head_office_location(emps) -> str | None:
    """The location most Head Office people have in Pocket HRMS (e.g. the main office)."""
    c = Counter(e.location for e in emps if (e.category or "") == HEAD_OFFICE and e.location and e.location.strip() not in ("", "0"))
    return c.most_common(1)[0][0] if c else None


def as_head_office(emps, codes) -> list:
    """`emps` with the Head Office Sales people (codes) shown as Head Office."""
    if not codes:
        return list(emps)
    emps = list(emps)
    home = head_office_location(emps)
    return [AtHeadOffice(e, home) if norm_code(e.code) in codes else e for e in emps]


def _employees(s: Session, scope: Scope) -> list:
    active = list(s.scalars(select(PocketEmployee).where(PocketEmployee.is_active.is_(True), PocketEmployee.missing_since.is_(None))))
    return [e for e in as_head_office(active, scope.at_head_office | scope.codes) if scope.includes(e)]


def _people(s: Session, day: date, scope: Scope):
    emps = [e for e in _employees(s, scope) if e.date_of_joining is None or e.date_of_joining <= day]
    att = {norm_code(a.employee_code): a for a in s.scalars(select(PocketAttendance).where(PocketAttendance.attendance_date == day))}
    ds = {norm_code(d.employee_code): d for d in s.scalars(select(PocketDayStatus).where(PocketDayStatus.attendance_date == day))}
    for e in emps:
        code = norm_code(e.code)
        yield e, att.get(code), ds.get(code)


def _last_sync(s: Session, kind: str) -> str | None:
    t = s.scalar(select(PocketSyncRun.finished_at).where(PocketSyncRun.sync_type == kind, PocketSyncRun.status == "SUCCESS")
                 .order_by(PocketSyncRun.id.desc()))
    return ensure_utc(t).isoformat() if t else None


def live_today(s: Session, today: date, flexi_until: str, categories: "Scope | tuple[str, ...] | None" = DEFAULT_CATEGORIES,
               group: str = "location", every_minutes: int | None = None, day: date | None = None) -> dict:
    """Today (or `day`, any earlier day) from the synced Pocket HRMS tables."""
    scope = as_scope(categories)
    day = day if day is not None else latest_day(s, today)
    out: dict = {"source": SOURCE, "today": today.isoformat(), "date": day.isoformat() if day else None, "is_today": day == today,
                 "categories": list(scope.categories) if scope.categories is not None else None,
                 "pocket_sales": len(scope.codes), "group": group, "every_minutes": every_minutes,
                 "synced": {"attendance": _last_sync(s, "ATTENDANCE"), "day_status": _last_sync(s, "DAY_STATUS"),
                            "employees": _last_sync(s, "EMPLOYEES")},
                 "available_categories": sorted({c for (c,) in s.execute(select(PocketEmployee.category).distinct()) if c})}
    if day is None:
        return {**out, "expected": 0, "counts": {k: 0 for k in STATES}, "late": 0, "arrivals": [], "groups": [], "by_category": [], "labels": labels_for(day, today)}
    late_limit = _minutes(flexi_until) or 11 * 60
    counts: Counter = Counter()
    arrivals: Counter = Counter()
    late = 0
    first_in: list[int] = []
    groups: dict[str, Counter] = defaultdict(Counter)
    by_cat: dict[str, Counter] = defaultdict(Counter)
    for e, a, d in _people(s, day, scope):
        st = _state(a, d)
        counts[st] += 1
        g = groups[_key(e, d, group)]
        c = by_cat[_key(e, d, "category")]
        for x in (g, c):
            x["expected"] += 1
            x[st] += 1
        m = _minutes(a.in_time) if a is not None else None
        if m is not None:
            first_in.append(m)
            for label, lo, hi in ARRIVAL_BUCKETS:
                if lo <= m < hi:
                    arrivals[label] += 1
            if m > late_limit:
                late += 1
                g["late"] += 1
                c["late"] += 1
    expected = sum(counts.values())
    working = expected - counts["off"]
    arrived = counts["in_office"] + counts["left"]
    rows = _group_rows(groups)
    rows.sort(key=lambda r: (r["present_pct"] is None, r["present_pct"] if r["present_pct"] is not None else 0, r["name"]))
    first_in.sort()
    return {**out, "expected": expected, "counts": {k: counts.get(k, 0) for k in STATES}, "labels": labels_for(day, today),
            "present_pct": round(100 * (arrived + counts["on_duty"]) / working, 1) if working else None,
            "late": late, "late_after": flexi_until,
            "median_in": f"{first_in[len(first_in) // 2] // 60:02d}:{first_in[len(first_in) // 2] % 60:02d}" if first_in else None,
            "arrivals": [{"label": label, "from": f"{lo // 60:02d}:{lo % 60:02d}", "count": arrivals.get(label, 0), "late": lo >= late_limit}
                         for label, lo, _ in ARRIVAL_BUCKETS],
            "groups": rows,
            # always by employee category (Head Office, Plant ...), whatever `group` is: the hero shows one column per category
            "by_category": sorted(_group_rows(by_cat), key=lambda r: r["name"])}


def _group_rows(groups: dict[str, Counter]) -> list[dict]:
    rows = []
    for name, g in merge_spellings(groups).items():
        w = g["expected"] - g["off"]
        present = g["in_office"] + g["left"] + g["on_duty"]
        rows.append({"name": name, "expected": g["expected"], "arrived": g["in_office"] + g["left"], "in_office": g["in_office"],
                     "on_duty": g["on_duty"], "leave": g["leave"], "not_in": g["not_in"], "late": g["late"],
                     "present_pct": round(100 * present / w, 1) if w else None})
    return rows


def live_people(s: Session, today: date, flexi_until: str, state: str = "", categories: "Scope | tuple[str, ...] | None" = DEFAULT_CATEGORIES,
                group: str = "", name: str = "", late: bool = False, arrived: str = "", day: date | None = None) -> dict:
    scope = as_scope(categories)
    day = day if day is not None else latest_day(s, today)
    window = next(((lo, hi) for label, lo, hi in ARRIVAL_BUCKETS if label == arrived), None)
    labels = labels_for(day, today)
    rows = []
    if day is not None:
        late_limit = _minutes(flexi_until) or 11 * 60
        for e, a, d in _people(s, day, scope):
            st = _state(a, d)
            if state and st != state:
                continue
            m = _minutes(a.in_time) if a is not None else None
            if late and not (m is not None and m > late_limit):
                continue
            if window and not (m is not None and window[0] <= m < window[1]):
                continue
            if group and canon(_key(e, d, group)) != canon(name):
                continue
            rows.append({"code": e.code, "name": e.name, "department": e.department, "hod": e.hod_name, "location": e.location,
                         "status": labels[st], "in": a.in_time if a else None, "out": a.out_time if a else None,
                         "manager": d.reporting_manager_name if d else None, "application": d.apply_type if d else None})
    rows.sort(key=lambda r: (r["in"] or "99:99", r["code"]))
    return {"source": SOURCE, "date": day.isoformat() if day else None, "total": len(rows), "rows": rows}


def _anniversary(doj: date, today: date) -> date:
    try:
        return doj.replace(year=today.year)
    except ValueError:                                               # 29-Feb joiners: 28-Feb in other years
        return date(today.year, 2, 28)


def _month_end(y: int, m: int) -> date:
    return (date(y + (m == 12), m % 12 + 1, 1)) - timedelta(days=1)


def _on_roll(e: PocketEmployee, day: date) -> bool:
    """On the roll at the end of `day`: joined by then and not yet past the last working day. Without a last working
    day, an inactive record counts as gone (Pocket HRMS sometimes deactivates without one)."""
    if e.date_of_joining is None or e.date_of_joining > day:
        return False
    if e.last_working_date is not None:
        return e.last_working_date >= day
    return bool(e.is_active) and e.missing_since is None


def people_events(s: Session, today: date, days: int = 30, category: str = "", ho_codes=()) -> dict:
    """Joiners and leavers in the last `days`, people serving notice, work anniversaries in the next 7 days and the next
    holidays; plus headcount, net change, annualised attrition, a 12-month joiner / leaver / headcount series and where
    joiners and leavers are, by category and department. `category` ("" = everyone) narrows every figure but holidays."""
    since = today - timedelta(days=days - 1)
    every = as_head_office(s.scalars(select(PocketEmployee)), frozenset(norm_code(c) for c in ho_codes if c))
    categories = sorted({e.category for e in every if e.category})
    emps = [e for e in every if not category or (e.category or "") == category]
    active = [e for e in emps if e.is_active and e.missing_since is None]

    def card(e, when: date | None, extra: dict | None = None) -> dict:
        return {"code": e.code, "name": e.name, "department": e.department, "designation": e.designation, "location": e.location,
                "category": e.category, "date": when.isoformat() if when else None, **(extra or {})}

    join_e = [e for e in active if e.date_of_joining and since <= e.date_of_joining <= today]
    leave_e = [e for e in emps if e.last_working_date and since <= e.last_working_date <= today]
    joiners = sorted((card(e, e.date_of_joining) for e in join_e), key=lambda r: r["date"], reverse=True)
    leavers = sorted((card(e, e.last_working_date, {"tenure_years": round((e.last_working_date - e.date_of_joining).days / 365.25, 1)
                                                    if e.date_of_joining else None}) for e in leave_e),
                     key=lambda r: r["date"], reverse=True)
    notice = sorted((card(e, e.resignation_date, {"last_day": e.last_working_date.isoformat() if e.last_working_date else None,
                                                  "days_left": (e.last_working_date - today).days if e.last_working_date else None})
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

    start_n = sum(1 for e in emps if _on_roll(e, since - timedelta(days=1)))
    avg_n = (start_n + len(active)) / 2
    attrition = round(100 * len(leave_e) / avg_n * 365 / days, 1) if avg_n else None
    months = []
    y, m = today.year, today.month
    for _ in range(12):
        months.append((y, m))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    monthly = []
    for y, m in reversed(months):
        first, last = date(y, m, 1), min(_month_end(y, m), today)
        monthly.append({"month": f"{y}-{m:02d}", "partial": last < _month_end(y, m),
                        "joiners": sum(1 for e in emps if e.date_of_joining and first <= e.date_of_joining <= last),
                        "leavers": sum(1 for e in emps if e.last_working_date and first <= e.last_working_date <= last),
                        "headcount": sum(1 for e in emps if _on_roll(e, last))})

    def split(attr: str) -> list[dict]:
        spell = fold_counter(Counter((getattr(e, attr) or "").strip() or NOT_SET for e in every))   # one spelling per name
        name = {canon(k): k for k in spell}
        pick = lambda e: name.get(canon((getattr(e, attr) or "").strip() or NOT_SET), NOT_SET)  # noqa: E731
        j = Counter(pick(e) for e in join_e)
        lv = Counter(pick(e) for e in leave_e)
        hc = Counter(pick(e) for e in active)
        return sorted(({"name": k, "joiners": j[k], "leavers": lv[k], "headcount": hc[k]} for k in set(j) | set(lv)),
                      key=lambda r: (-(r["joiners"] + r["leavers"]), r["name"]))

    hol: dict[date, dict] = {}
    for h in s.scalars(select(PocketHoliday).where(PocketHoliday.holiday_date >= today, PocketHoliday.missing_since.is_(None))
                       .order_by(PocketHoliday.holiday_date)):
        x = hol.setdefault(h.holiday_date, {"date": h.holiday_date.isoformat(), "name": h.name, "locations": set(), "optional": h.is_optional})
        x["locations"].add(h.location)
    holidays = [{**v, "locations": sorted(v["locations"]), "days_away": (d - today).days, "weekday": d.strftime("%a")}
                for d, v in sorted(hol.items())[:6]]
    return {"source": "Pocket HRMS Employee Master and Get Holidays APIs", "today": today.isoformat(), "window_days": days,
            "from": since.isoformat(), "category": category, "categories": categories,
            "summary": {"headcount": len(active), "start_headcount": start_n, "joiners": len(join_e), "leavers": len(leave_e),
                        "net": len(join_e) - len(leave_e), "notice": len(notice), "attrition_pct": attrition},
            "monthly": monthly, "by_category": split("category"), "by_department": split("department")[:12],
            "joiners": joiners, "leavers": leavers, "notice": notice, "anniversaries": anniv, "holidays": holidays,
            "synced": _last_sync(s, "EMPLOYEES")}




MAX_HISTORY_DAYS = 92


def _hhmm(m: int | None) -> str | None:
    return f"{m // 60:02d}:{m % 60:02d}" if m is not None else None


def _median(values: list[int]) -> int | None:
    v = sorted(values)
    return v[len(v) // 2] if v else None


def _range_rows(s: Session, start: date, end: date):
    att = {(a.attendance_date, norm_code(a.employee_code)): a for a in s.scalars(
        select(PocketAttendance).where(PocketAttendance.attendance_date.between(start, end)))}
    ds = {(d.attendance_date, norm_code(d.employee_code)): d for d in s.scalars(
        select(PocketDayStatus).where(PocketDayStatus.attendance_date.between(start, end)))}
    return att, ds


def _period(s: Session, start: date, end: date, today: date, late_limit: int, scope: Scope, group: str, detail: bool) -> dict:
    """Every day of start..end for the people in scope. Days Pocket HRMS has nothing for are skipped (not counted as
    absent). Today is marked partial and is not counted in the absence figures."""
    emps = _employees(s, scope)
    att, ds = _range_rows(s, start, end)
    have = {d for d, _ in att} | {d for d, _ in ds}
    days, totals, first_all = [], Counter(), []
    cells: dict[str, dict[date, Counter]] = defaultdict(lambda: defaultdict(Counter))
    person: dict[str, Counter] = defaultdict(Counter)
    person_in: dict[str, list[int]] = defaultdict(list)
    d = start
    while d <= end:
        if d in have:
            counts, late, first = Counter(), 0, []
            for e in emps:
                if e.date_of_joining is not None and e.date_of_joining > d:
                    continue
                code = norm_code(e.code)
                a, st_row = att.get((d, code)), ds.get((d, code))
                st = _state(a, st_row)
                counts[st] += 1
                m = _minutes(a.in_time) if a is not None else None
                is_late = m is not None and m > late_limit
                if m is not None:
                    first.append(m)
                late += is_late
                if detail:
                    c = cells[_key(e, st_row, group)][d]
                    c["expected"] += 1
                    c[st] += 1
                    p = person[code]
                    p["late"] += is_late
                    p["late_minutes"] += (m - late_limit) if is_late else 0
                    if d != today:
                        p["absent"] += st == "not_in"
                        p["leave"] += st == "leave"
                        p["worked"] += st in ("in_office", "left", "on_duty")
                    if m is not None:
                        person_in[code].append(m)
            working = sum(counts.values()) - counts["off"]
            present = counts["in_office"] + counts["left"] + counts["on_duty"]
            days.append({"date": d.isoformat(), "weekday": d.strftime("%a"), "partial": d == today, "expected": sum(counts.values()),
                         "working": working, "counts": {k: counts.get(k, 0) for k in STATES}, "late": late,
                         "present_pct": round(100 * present / working, 1) if working else None, "median_in": _hhmm(_median(first))})
            totals["working"] += working
            totals["present"] += present
            totals["late"] += late
            totals["days"] += 1 if working else 0
            if d != today:
                totals["absent"] += counts["not_in"]
                totals["leave"] += counts["leave"]
                totals["on_duty"] += counts["on_duty"]
            first_all.extend(first)
        d += timedelta(days=1)
    summary = {"days": totals["days"], "present_pct": round(100 * totals["present"] / totals["working"], 1) if totals["working"] else None,
               "late": totals["late"], "late_per_day": round(totals["late"] / totals["days"], 1) if totals["days"] else None,
               "absent_days": totals["absent"], "leave_days": totals["leave"], "on_duty_days": totals["on_duty"],
               "median_in": _hhmm(_median(first_all))}
    out = {"days": days, "summary": summary}
    if not detail:
        return out
    dates = [x["date"] for x in days]
    hm_rows = []
    for name, by_day in merge_spellings(cells).items():
        vals, num, den = [], 0, 0
        for x in days:
            c = by_day.get(date.fromisoformat(x["date"]))
            w = (c["expected"] - c["off"]) if c else 0
            p = (c["in_office"] + c["left"] + c["on_duty"]) if c else 0
            vals.append(round(100 * p / w, 1) if w else None)
            num, den = num + p, den + w
        hm_rows.append({"name": name, "values": vals, "average": round(100 * num / den, 1) if den else None,
                        "people": max((c["expected"] for c in by_day.values()), default=0)})
    hm_rows.sort(key=lambda r: (r["average"] is None, r["average"] if r["average"] is not None else 0, r["name"]))
    by_code = {norm_code(e.code): e for e in emps}

    def who(code: str, extra: dict) -> dict:
        e = by_code[code]
        return {"code": e.code, "name": e.name, "department": e.department, "location": e.location, "category": e.category, **extra}

    late_people = sorted((who(c, {"late_days": p["late"], "avg_late_min": round(p["late_minutes"] / p["late"]) if p["late"] else 0,
                                  "typical_in": _hhmm(_median(person_in[c]))})
                          for c, p in person.items() if p["late"]), key=lambda r: (-r["late_days"], -r["avg_late_min"], r["code"]))
    absent_people = sorted((who(c, {"absent_days": p["absent"], "leave_days": p["leave"], "worked_days": p["worked"]})
                            for c, p in person.items() if p["absent"]), key=lambda r: (-r["absent_days"], r["code"]))
    out["heatmap"] = {"dates": dates, "groups": [r["name"] for r in hm_rows], "values": [r["values"] for r in hm_rows],
                      "averages": [r["average"] for r in hm_rows], "people": [r["people"] for r in hm_rows]}
    out["late_people"] = late_people[:25]
    out["absent_people"] = absent_people[:25]
    return out


def history(s: Session, start: date, end: date, today: date, flexi_until: str, scope: Scope, group: str = "location") -> dict:
    """Pocket HRMS attendance over a range (at most MAX_HISTORY_DAYS), with the same-length period before it for
    comparison: daily series, a group x day heat map, and who was late or absent most often."""
    late_limit = _minutes(flexi_until) or 11 * 60
    cur = _period(s, start, end, today, late_limit, scope, group, detail=True)
    length = (end - start).days + 1
    prev = _period(s, start - timedelta(days=length), start - timedelta(days=1), today, late_limit, scope, group, detail=False)
    first = s.scalar(select(func.min(PocketAttendance.attendance_date)))
    return {"source": SOURCE, "from": start.isoformat(), "to": end.isoformat(), "group": group, "late_after": flexi_until,
            "categories": list(scope.categories) if scope.categories is not None else None, "pocket_sales": len(scope.codes),
            "first_day": first.isoformat() if first else None, **cur,
            "previous": {"from": (start - timedelta(days=length)).isoformat(), "to": (start - timedelta(days=1)).isoformat(),
                         **prev["summary"]}}
