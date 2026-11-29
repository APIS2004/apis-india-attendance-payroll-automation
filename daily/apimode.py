"""Module 1 API mode (phase P13): build a Head Office day from Pocket HRMS instead of the uploaded Attendance Summary and
On Duty Report.

How it works - nothing is guessed:
  * HR maps every Pocket HRMS value once (Settings > API mode): each day Status ("Present", "Half Day Present", "Weekly
    Off", ...) and each application type ("OD - FH", "PL - FD", ...) gets a Module 1 meaning:
        PUNCHES         decide from the punches with the counting rules (as for a normal Attendance Summary row)
        LEAVE           leave (full day), with the leave code HR gives (e.g. PL)
        HALF_DAY_LEAVE  leave for half a day, with its leave code
        WEEK_OFF        weekly off           HOLIDAY  holiday
        ON_DUTY         on duty (full day)   WFH      work from home
        IGNORE          (applications only) the application does not change the day
  * A day that contains a value HR has not mapped is NOT built: the screen lists the values to map.
  * Only APPROVED applications are applied. A pending one is shown in the build report and changes nothing (as for the
    uploaded On Duty Report).
  * The day is built as the same rows the Attendance Summary parser produces (ingestion.reshapers), so the counting
    rules, the Permission Report, HOD routing, emails, history and the day check stay exactly as for an uploaded day.
  * The Permission Report is still uploaded: no permission data was found in the Pocket HRMS APIs.

Modes: off (default) | parallel (the API day is computed and compared with the uploaded day; nothing is stored) |
on (the day may be built from Pocket HRMS; emails always wait on the Approve emails screen; uploading files stays
possible as a fallback and replaces the API day as a new version).
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.config import Rules, Settings
from database.models.daily import AppSetting, DayUpload, EmployeeDay
from database.models.staff import PocketAttendance, PocketDayStatus, PocketEmployee

KEY = "api_mode"
MODES = ("off", "parallel", "on")
KINDS = ("PUNCHES", "LEAVE", "HALF_DAY_LEAVE", "WEEK_OFF", "HOLIDAY", "ON_DUTY", "WFH", "IGNORE")
KIND_LABEL = {"PUNCHES": "Decide from punches", "LEAVE": "Leave (full day)", "HALF_DAY_LEAVE": "Leave (half day)",
              "WEEK_OFF": "Week off", "HOLIDAY": "Holiday", "ON_DUTY": "On duty", "WFH": "Work from home",
              "IGNORE": "Ignore (application only)"}
NEEDS_CODE = ("LEAVE", "HALF_DAY_LEAVE")
APPROVED = "Approved"
SOURCE_NAME = "Pocket HRMS API (Get Attendance)"
API, FILES = "API", "FILES"


class NotReady(ValueError):
    """The day cannot be built from Pocket HRMS (shown to HR as-is)."""

    def __init__(self, message: str, unmapped: dict | None = None) -> None:
        super().__init__(message)
        self.unmapped = unmapped or {}


# ------------------------------------------------------------------ settings
def default_config() -> dict:
    return {"mode": "off", "status_map": {}, "apply_map": {}, "categories": [], "updated_by": None}


def get_config(session: Session) -> dict:
    row = session.get(AppSetting, KEY)
    return {**default_config(), **(json.loads(row.value) if row else {})}


def _clean_target(t: dict, *, application: bool) -> dict:
    kind = str((t or {}).get("kind") or "").upper()
    if kind not in KINDS or (kind == "IGNORE" and not application):
        raise ValueError(f"Unknown meaning {kind!r}.")
    code = str((t or {}).get("code") or "").strip().upper()[:10]
    if kind in NEEDS_CODE and not code:
        raise ValueError("A leave meaning needs the leave code (for example PL).")
    return {"kind": kind, "code": code or None}


def save_config(session: Session, cfg: dict, actor: str) -> dict:
    mode = str(cfg.get("mode") or "off").lower()
    if mode not in MODES:
        raise ValueError("Mode must be off, parallel or on.")
    out = {"mode": mode,
           "status_map": {str(k)[:80]: _clean_target(v, application=False) for k, v in (cfg.get("status_map") or {}).items() if str(k).strip()},
           "apply_map": {str(k)[:80]: _clean_target(v, application=True) for k, v in (cfg.get("apply_map") or {}).items() if str(k).strip()},
           "categories": sorted({str(c).strip()[:100] for c in (cfg.get("categories") or []) if str(c).strip()}),
           "updated_by": actor}
    if mode == "on":
        missing = unmapped_values(session, out)
        if missing["status"] or missing["apply_type"]:
            raise NotReady("Map every Pocket HRMS value seen in the last 45 days before switching API mode on.", missing)
    row = session.get(AppSetting, KEY) or AppSetting(key=KEY)
    row.value, row.updated_by = json.dumps(out), actor
    session.add(row)
    session.flush()
    return out


def is_on(session: Session) -> bool:
    return get_config(session)["mode"] == "on"


# ------------------------------------------------------------------ the values Pocket HRMS uses
def values_seen(session: Session, days: int = 45, today: date | None = None) -> dict:
    from datetime import timedelta

    from core.timeutils import today_ist

    since = (today or today_ist()) - timedelta(days=days)
    st, ap = Counter(), Counter()
    for s, a, ast in session.execute(select(PocketDayStatus.status, PocketDayStatus.apply_type, PocketDayStatus.apply_status)
                                     .where(PocketDayStatus.attendance_date >= since)):
        st[s or "(blank)"] += 1
        if a:
            ap[a] += 1
    return {"status": dict(st.most_common()), "apply_type": dict(ap.most_common()), "since": since.isoformat()}


def unmapped_values(session: Session, cfg: dict | None = None, day: date | None = None) -> dict:
    cfg = cfg or get_config(session)
    if day is None:
        seen = values_seen(session)
        st, ap = set(seen["status"]), set(seen["apply_type"])
    else:
        rows = session.execute(select(PocketDayStatus.status, PocketDayStatus.apply_type, PocketDayStatus.apply_status)
                               .where(PocketDayStatus.attendance_date == day)).all()
        st = {s or "(blank)" for s, _, _ in rows}
        ap = {a for _, a, ast in rows if a and ast == APPROVED}
    return {"status": sorted(v for v in st if v not in cfg["status_map"]),
            "apply_type": sorted(v for v in ap if v not in cfg["apply_map"])}


# ------------------------------------------------------------------ build the Attendance Summary rows
def _type_day(target: dict, rules: Rules) -> tuple[str, str]:
    kind = target["kind"]
    if kind == "LEAVE":
        return target["code"], "Full Day"
    if kind == "HALF_DAY_LEAVE":
        return target["code"], "Half Day"
    if kind == "WEEK_OFF":
        return "WO", ""
    if kind == "HOLIDAY":
        return "HO", ""
    if kind == "ON_DUTY":
        if not rules.on_duty_codes:
            raise NotReady("Counting rules have no on-duty code; add one (Settings > Counting rules).")
        return rules.on_duty_codes[0].strip().upper(), "Full Day"
    if kind == "WFH":
        if not rules.wfh_codes:
            raise NotReady("Counting rules have no work-from-home code; add one (Settings > Counting rules).")
        return rules.wfh_codes[0].strip().upper(), "Full Day"
    return "", ""


def build_rows(session: Session, day: date, rules: Rules, cfg: dict | None = None) -> tuple[list[dict], dict]:
    """(rows shaped like the reshaped Attendance Summary, build report). Raises NotReady when the day has no Pocket HRMS
    day status or holds a value HR has not mapped."""
    cfg = cfg or get_config(session)
    statuses = list(session.scalars(select(PocketDayStatus).where(PocketDayStatus.attendance_date == day)
                                    .order_by(PocketDayStatus.employee_code)))
    if not statuses:
        raise NotReady(f"No Pocket HRMS day status synchronised for {day:%d-%b-%Y} (Sync Centre > Sync day status).")
    missing = unmapped_values(session, cfg, day)
    if missing["status"] or missing["apply_type"]:
        raise NotReady(f"{day:%d-%b-%Y} has Pocket HRMS values that are not mapped yet.", missing)
    emps = {e.code: e for e in session.scalars(select(PocketEmployee))}
    punches = {a.employee_code: a for a in session.scalars(select(PocketAttendance).where(PocketAttendance.attendance_date == day))}
    cats = {c.casefold() for c in cfg["categories"]}
    rows, report = [], Counter()
    pending: list[dict] = []
    for d in statuses:
        e = emps.get(d.employee_code)
        if e is None:
            report["not_in_pocket_master"] += 1
            continue
        if cats and (e.category or "").casefold() not in cats:
            report["other_category"] += 1
            continue
        target = cfg["status_map"][d.status or "(blank)"]
        if d.apply_type and d.apply_status == APPROVED:
            app = cfg["apply_map"][d.apply_type]
            if app["kind"] != "IGNORE":
                target = app
                report["applications_applied"] += 1
        elif d.apply_type:
            pending.append({"code": d.employee_code, "application": d.apply_type, "status": d.apply_status or "(no status)"})
        typ, portion = _type_day(target, rules)
        a = punches.get(d.employee_code)
        in_t = d.in_time or (a.in_time if a else None) or ""
        out_t = d.out_time or (a.out_time if a else None) or ""
        if in_t and out_t and in_t == out_t:
            out_t = ""
        n = int(bool(in_t)) + int(bool(out_t))
        rows.append({"Code": d.employee_code, "Name": e.name, "Category": e.category or "Unassigned", "Date": f"{day:%d/%m/%Y}",
                     "Shift Name": d.planned_shift or "", "In Time": in_t, "Out Time": out_t if n == 2 else "",
                     "Punches": str(n), "Type": typ, "Day": portion, "Derived Status": "",
                     "Department": e.department or "", "Designation": e.designation or "", "HRMS Type": d.status or "",
                     "WFH Remark": ""})
        report["rows"] += 1
    if not rows:
        raise NotReady(f"No employee of the chosen categories in the Pocket HRMS day status of {day:%d-%b-%Y}.")
    return rows, {**dict(report), "pending_applications": pending}


def incoming(session: Session, day: date, rules: Rules, cfg: dict | None = None):
    """A ready-made 'Attendance Summary' Incoming for daily.service, built from Pocket HRMS."""
    from daily.service import Incoming

    rows, report = build_rows(session, day, rules, cfg)
    return Incoming("HRMS", SOURCE_NAME, b"", day, hrms_rows=rows), report


# ------------------------------------------------------------------ parallel run: API day vs the uploaded day
def compare(session: Session, settings: Settings, day: date) -> dict:
    """Compute the day from Pocket HRMS (nothing stored) and compare each person with the uploaded day."""
    from daily import service
    from daily.settings_store import get_rules

    up = service.current_upload(session, day)
    if up is None or getattr(up, "data_source", FILES) == API:
        raise NotReady(f"No uploaded (file-based) day for {day:%d-%b-%Y} to compare with.")
    rules = get_rules(session, settings)
    inc, report = incoming(session, day, rules)
    perm = service._stored(settings, up.permission_path, up.permission_filename)
    _, results, _ = service._analyse(session, inc, perm, rules, None)
    api = {r.code.upper(): r for r in results}
    files = {r.employee_code.upper(): r for r in session.scalars(select(EmployeeDay).where(EmployeeDay.upload_id == up.upload_id))}
    pocket = {d.employee_code: d for d in session.scalars(select(PocketDayStatus).where(PocketDayStatus.attendance_date == day))}
    items, counts = [], Counter()
    for code in sorted(set(api) | set(files)):
        a, f = api.get(code), files.get(code)
        if a and f:
            kind = "SAME" if a.status == f.status and a.late_minutes == f.late_minutes else "STATUS_DIFFERS" \
                if a.status != f.status else "LATE_DIFFERS"
        else:
            kind = "ONLY_IN_FILE" if f else "ONLY_IN_API"
        counts[kind] += 1
        if kind != "SAME":
            p = pocket.get(code)
            items.append({"code": code, "name": (f.employee_name if f else a.name) or "", "kind": kind,
                          "file_status": f.status if f else None, "api_status": a.status if a else None,
                          "file_late": f.late_minutes if f else None, "api_late": a.late_minutes if a else None,
                          "pocket_status": p.status if p else None, "pocket_application": " ".join(
                              x for x in ((p.apply_type, p.apply_status) if p else ()) if x) or None})
    both = counts["SAME"] + counts["STATUS_DIFFERS"] + counts["LATE_DIFFERS"]
    return {"date": day.isoformat(), "counts": dict(counts), "compared": both,
            "agreement_pct": round(100 * counts["SAME"] / both, 1) if both else None, "items": items, "build": report,
            "file_employees": len(files), "api_employees": len(api)}


# ------------------------------------------------------------------ build and store the day (mode "on")
def build_day(session: Session, settings: Settings, day: date, actor: str, *, plan_emails: bool = True,
              require_on: bool = True) -> tuple[DayUpload, dict]:
    """Store the day built from Pocket HRMS as the current version (history kept) and prepare the emails for approval.
    The day's uploaded Permission Report, if any, is kept and applied."""
    from daily import service
    from daily.settings_store import get_rules
    from security.audit import record_activity

    if require_on and not is_on(session):
        raise NotReady("API mode is not on (Settings > API mode).")
    rules = get_rules(session, settings)
    inc, report = incoming(session, day, rules)
    existing = service.current_upload(session, day)
    perm = service._stored(settings, existing.permission_path, existing.permission_filename) if existing else None
    _, results, insights = service._analyse(session, inc, perm, rules, None)
    insights.setdefault("sources", {})
    insights["sources"]["api_mode"] = {"source": SOURCE_NAME, **{k: v for k, v in report.items() if k != "pending_applications"},
                                       "pending_applications": len(report["pending_applications"])}
    if existing:
        existing.is_current = False
    up = DayUpload(report_date=day, is_current=True, employees=len(results), insights=json.dumps(insights),
                   rules=rules.model_dump_json(), uploaded_by=actor, original_filename=SOURCE_NAME, data_source=API)
    if existing:
        for col in ("permission_filename", "permission_path", "permission_sha256"):
            setattr(up, col, getattr(existing, col))
    session.add(up)
    session.flush()
    service._store_rows(session, up.upload_id, results)
    record_activity(session, "DAY_BUILT_FROM_API", "SUCCESS", username=actor,
                    detail={"date": day.isoformat(), "employees": len(results), "replaced": existing.upload_id if existing else None})
    if not plan_emails:
        return up, {"employees": len(results), **report}
    items, note = service.plan_and_maybe_send(session, settings, up, actor, mode=service.MANUAL)   # HR confirms first
    return up, {"employees": len(results), "emails": len(items), "note": note, **report}
