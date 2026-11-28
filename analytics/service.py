"""Analytics over stored data (phase P9). Every number is read from what the modules already stored; nothing is invented.

Sources
  Head Office attendance  day_upload.insights (Module 1's own per-day summaries: company, category and HOD scopes)
  Field sales attendance  sales_day_upload.summary (Module 2's per-day summaries)
  Workforce movement      pocket_employee date_of_joining / last_working_date (Pocket HRMS master)

Forecast (a projection, not a target)
  For each future working day: the mean of the same weekday over the last WEEKS weeks of history, with an 80 % range
  (mean ± 1.2816 × sample standard deviation). A weekday is a working day when it has at least MIN_POINTS observations
  in that window (Sundays without uploads are therefore skipped). Holidays and one-off events are not modelled.
  Accuracy is shown by a backtest: the same rule predicts each of the last BACKTEST_WEEKS weeks from the data before
  it, and the mean absolute error (in percentage points) is reported with the number of days tested.
"""

from __future__ import annotations

import json
import statistics
from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models.daily import DayUpload
from database.models.sales import SalesDayUpload
from database.models.staff import PocketEmployee

WEEKS = 8
MIN_POINTS = 3
BACKTEST_WEEKS = 4
Z80 = 1.2816
MAX_HORIZON = 10
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
METHOD = (f"Same-weekday average of the last {WEEKS} weeks, with an 80% range. A projection from history, not a target: "
          "holidays and one-off events are not modelled.")


# ---------------------------------------------------------------- forecast (pure, tested on its own)
def _predict(history: list[tuple[date, float]], day: date) -> tuple[float, float, float, int] | None:
    start = day - timedelta(weeks=WEEKS)
    same = [v for d, v in history if start <= d < day and d.weekday() == day.weekday()]
    if len(same) < MIN_POINTS:
        return None
    mean = statistics.fmean(same)
    sd = statistics.stdev(same) if len(same) > 1 else 0.0
    return mean, max(0.0, mean - Z80 * sd), min(100.0, mean + Z80 * sd), len(same)


def forecast(series: list[tuple[date, float | None]], horizon: int = 7) -> dict:
    history = sorted((d, float(v)) for d, v in series if v is not None)
    if not history:
        return {"available": False, "reason": "No history in this range.", "method": METHOD, "points": []}
    last = history[-1][0]
    window = [d for d, _ in history if d > last - timedelta(weeks=WEEKS)]
    working = {wd for wd in range(7) if sum(1 for d in window if d.weekday() == wd) >= MIN_POINTS}
    if not working:
        return {"available": False, "method": METHOD, "points": [],
                "reason": f"Needs at least {MIN_POINTS} processed days per weekday in the last {WEEKS} weeks."}
    points, day = [], last
    while len(points) < min(horizon, MAX_HORIZON) and day < last + timedelta(days=21):
        day += timedelta(days=1)
        if day.weekday() not in working:
            continue
        p = _predict(history, day)
        if p:
            points.append({"date": day.isoformat(), "value": round(p[0], 1), "low": round(p[1], 1), "high": round(p[2], 1), "n": p[3]})
    tested = [(d, v) for d, v in history if d > last - timedelta(weeks=BACKTEST_WEEKS)]
    errors = [abs(p[0] - v) for d, v in tested if (p := _predict(history, d))]
    return {"available": bool(points), "method": METHOD, "points": points,
            "reason": None if points else "Not enough history for the next working days.",
            "backtest": {"mae": round(statistics.fmean(errors), 1) if errors else None, "days": len(errors)}}


# ---------------------------------------------------------------- helpers
def _avg(values: list[float | None]) -> float | None:
    vs = [v for v in values if v is not None]
    return round(statistics.fmean(vs), 1) if vs else None


def _compare(cur: list[dict], prev: list[dict], keys: tuple[str, ...]) -> dict:
    out = {}
    for k in keys:
        a, b = _avg([r[k] for r in cur]), _avg([r[k] for r in prev])
        out[k] = {"current": a, "previous": b, "change": round(a - b, 1) if a is not None and b is not None else None}
    return out


def _weekday_profile(rows: list[dict], key: str) -> list[dict]:
    by: dict[int, list[float]] = defaultdict(list)
    for r in rows:
        if r[key] is not None:
            by[date.fromisoformat(r["date"]).weekday()].append(r[key])
    return [{"weekday": WEEKDAYS[wd], "average": round(statistics.fmean(v), 1), "days": len(v)} for wd, v in sorted(by.items())]


# ---------------------------------------------------------------- Head Office (Module 1)
def m1_scopes(s: Session) -> list[dict]:
    """Scopes available on the latest processed day: company, categories and HODs."""
    up = s.scalar(select(DayUpload).where(DayUpload.is_current.is_(True)).order_by(DayUpload.report_date.desc()))
    if up is None:
        return []
    ins = json.loads(up.insights)
    out = [{"value": "ALL", "label": "Whole company", "kind": "company"}]
    out += [{"value": c, "label": c, "kind": "category"} for c in ins.get("categories", []) if c in ins["scopes"]]
    out += [{"value": h["scope"], "label": h["name"], "kind": "hod"} for h in sorted(ins.get("hods", []), key=lambda h: h["name"])]
    return out


def m1_attendance(s: Session, start: date, end: date, scope: str = "ALL", horizon: int = 7) -> dict:
    span = (end - start).days + 1
    prev_start, prev_end = start - timedelta(days=span), start - timedelta(days=1)
    ups = list(s.scalars(select(DayUpload).where(DayUpload.is_current.is_(True), DayUpload.report_date >= prev_start,
                                                 DayUpload.report_date <= end).order_by(DayUpload.report_date)))
    rows, prev_rows, heat = [], [], defaultdict(dict)
    for up in ups:
        ins = json.loads(up.insights)
        sc = ins["scopes"].get(scope)
        if sc is None:
            continue
        sm, c = sc["summary"], sc["summary"]["counts"]
        row = {"date": up.report_date.isoformat(), "attendance_pct": sm["attendance_pct"], "employees": sm["employees"],
               "tracked": sm["tracked"], "absent": c.get("ABSENT", 0), "missing_punch": c.get("MISSING_PUNCH", 0),
               "leave": c.get("LEAVE", 0), "late": sm["late"], "left_early": sm["left_early"], "avg_in_time": sm.get("avg_in_time")}
        (rows if up.report_date >= start else prev_rows).append(row)
        if up.report_date >= start and scope == "ALL":
            for h in ins.get("hods", []):
                heat[h["name"]][row["date"]] = h["attendance_pct"]
    # the forecast reads the whole recent history (not only the chosen range)
    hist_from = end - timedelta(weeks=WEEKS + BACKTEST_WEEKS)
    hist = [(r_date, json.loads(ins_txt)["scopes"].get(scope, {}).get("summary", {}).get("attendance_pct"))
            for r_date, ins_txt in s.execute(select(DayUpload.report_date, DayUpload.insights).where(
                DayUpload.is_current.is_(True), DayUpload.report_date >= hist_from, DayUpload.report_date <= end))]
    dates = [r["date"] for r in rows]
    groups = sorted(heat, key=lambda g: (_avg(list(heat[g].values())) is None, _avg(list(heat[g].values())) or 0))
    return {"source": "Module 1 day summaries (Pocket HRMS Attendance Summary, approved counting rules)", "scope": scope,
            "from": start.isoformat(), "to": end.isoformat(), "days": rows,
            "summary": _compare(rows, prev_rows, ("attendance_pct", "absent", "late", "missing_punch")),
            "previous_period": {"from": prev_start.isoformat(), "to": prev_end.isoformat(), "days": len(prev_rows)},
            "best_day": max(rows, key=lambda r: r["attendance_pct"] or -1, default=None),
            "worst_day": min(rows, key=lambda r: r["attendance_pct"] if r["attendance_pct"] is not None else 999, default=None),
            "weekday": _weekday_profile(rows, "attendance_pct"),
            "heatmap": {"groups": groups, "dates": dates, "values": [[heat[g].get(d) for d in dates] for g in groups],
                        "averages": [_avg(list(heat[g].values())) for g in groups]} if heat else None,
            "forecast": forecast(hist, horizon)}


# ---------------------------------------------------------------- Field sales (Module 2)
def m2_attendance(s: Session, start: date, end: date, horizon: int = 7) -> dict:
    span = (end - start).days + 1
    prev_start = start - timedelta(days=span)
    rows, prev_rows, hist = [], [], []
    for up in s.scalars(select(SalesDayUpload).where(SalesDayUpload.is_current.is_(True), SalesDayUpload.report_date >= prev_start,
                                                     SalesDayUpload.report_date <= end).order_by(SalesDayUpload.report_date)):
        sm = json.loads(up.summary or "{}")
        c = sm.get("counts", {})
        off = bool(sm.get("off_day"))
        row = {"date": up.report_date.isoformat(), "attendance_pct": None if off else sm.get("attendance_pct"), "people": up.people,
               "absent": c.get("ABSENT", 0), "late": c.get("LATE", 0), "needs_checking": sm.get("people_flagged", 0),
               "complete": sm.get("complete", True), "off_day": sm.get("off_day")}
        (rows if up.report_date >= start else prev_rows).append(row)
        if not off:
            hist.append((up.report_date, sm.get("attendance_pct")))
    return {"source": "Module 2 day summaries (Bizom reports 20447 / 4218 / 6472)", "from": start.isoformat(), "to": end.isoformat(),
            "days": rows, "summary": _compare(rows, prev_rows, ("attendance_pct", "absent", "needs_checking")),
            "incomplete_days": sum(1 for r in rows if not r["complete"]), "weekday": _weekday_profile(rows, "attendance_pct"),
            "forecast": forecast([h for h in hist if h[0] > end - timedelta(weeks=WEEKS + BACKTEST_WEEKS)], horizon)}


# ---------------------------------------------------------------- Workforce (Module 3)
def _month_ends(end: date, months: int) -> list[tuple[date, date]]:
    out, y, m = [], end.year, end.month
    for _ in range(months):
        first = date(y, m, 1)
        nxt = date(y + (m == 12), m % 12 + 1, 1)
        out.append((first, min(nxt - timedelta(days=1), end)))
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return list(reversed(out))


def workforce(s: Session, months: int = 12, today: date | None = None) -> dict:
    """Joiners, leavers and headcount by month from the Pocket HRMS dates. Employees without a joining date are counted
    in the coverage note and left out of the headcount line (no date is guessed)."""
    today = today or date.today()
    emps = list(s.scalars(select(PocketEmployee)))
    if not emps:
        return {"available": False, "reason": "Pocket HRMS is not synchronised yet.", "months": []}
    with_doj = [e for e in emps if e.date_of_joining]
    out = []
    for first, last in _month_ends(today, months):
        out.append({"month": first.strftime("%Y-%m"),
                    "joiners": sum(1 for e in with_doj if first <= e.date_of_joining <= last),
                    "leavers": sum(1 for e in emps if e.last_working_date and first <= e.last_working_date <= last),
                    "headcount": sum(1 for e in with_doj if e.date_of_joining <= last
                                     and (e.last_working_date is None or e.last_working_date > last))})
    active = [e for e in emps if e.is_active and e.missing_since is None]
    by_cat: dict[str, int] = defaultdict(int)
    for e in active:
        by_cat[e.category or "Not set"] += 1
    return {"available": True, "source": "Pocket HRMS employee master (joining / last working dates)", "months": out,
            "active": len(active), "total": len(emps), "joining_date_coverage": round(100 * len(with_doj) / len(emps), 1),
            "by_category": sorted(({"name": k, "count": v} for k, v in by_cat.items()), key=lambda r: -r["count"])}
