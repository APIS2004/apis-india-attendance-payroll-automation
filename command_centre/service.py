"""The Command Centre summary - every number is read from stored, validated data; nothing is estimated or invented.

Sections and their sources:
  workforce      Pocket HRMS employee master (pocket_employee) via the same rules as workforce/
  attendance     Module 1's latest processed day (day_upload.insights): statuses decided by the approved counting rules
  punches        Pocket HRMS Attendance API (pocket_attendance): punch telemetry only - the API has no present/absent verdict
  sales          Module 2's latest Bizom day (sales_day_upload) and the Sales category in Pocket HRMS
  data_health    Pocket HRMS sync runs, workforce conflicts, Bizom completeness
  modules        status of each module
  attention      actionable items; each has source, rule, date and a drill-down link
Read-only: nothing is written.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.timeutils import ensure_utc, now_utc
from database.models.daily import DayUpload, EmployeeDay, JobRun, MailItem
from database.models.sales import SalesDayUpload, SalesEmployeeDay, SalesJobRun, SalesMailItem
from database.models.staff import PocketAttendance, PocketEmployee, PocketSyncRun
import workforce

M1_SOURCE = "Module 1 - Pocket HRMS Attendance Summary file, approved counting rules"
PUNCH_SOURCE = "Pocket HRMS Attendance API (punches only, no present/absent verdict)"
SALES_SOURCE = "Module 2 - Bizom reports 20447 / 4218 / 6472"
BIZOM_REPORTS = (("20447", "attendance_file", "Attendance"), ("4218", "eod_file", "Attendance & EOD"), ("6472", "calls_file", "Call Variance"))
SYNC_EVERY_MINUTES = 10      # jobs.pocket_sync_minutes: the web app's own auto-sync (integrations/pockethrms/autoloop.py)
TREND_DAYS = 14


def _iso(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return ensure_utc(v).isoformat()
    return v.isoformat()


def _top(counter: Counter, n: int = 12) -> list[dict]:
    from command_centre.live import fold_counter       # spelling variants (TAMILNADU / Tamil Nadu) count as one

    return [{"name": k, "count": v} for k, v in fold_counter(counter).most_common(n)]


def workforce_summary(s: Session) -> dict:
    rows = list(s.scalars(select(PocketEmployee)))
    active = [e for e in rows if e.is_active and e.missing_since is None]
    last = s.scalar(select(PocketSyncRun.finished_at).where(PocketSyncRun.sync_type == "EMPLOYEES", PocketSyncRun.status == "SUCCESS")
                    .order_by(PocketSyncRun.id.desc()))
    return {"source": "Pocket HRMS Employee Master", "synced": bool(rows), "last_synced": _iso(last),
            "total": len(rows), "active": len(active), "inactive": len(rows) - len(active),
            "missing_from_pocket": sum(1 for e in rows if e.missing_since is not None),
            "by_category": _top(Counter(e.category or "Not set" for e in active), 20),
            "by_department": _top(Counter(e.department or "Not set" for e in active)),
            "by_location": _top(Counter(e.location or "Not set" for e in active)),
            "by_hod": _top(Counter(e.hod_name or "Not set" for e in active)),
            "by_status": _top(Counter(e.emp_status for e in rows), 20)}


def m1_attendance(s: Session, day: date | None = None) -> dict | None:
    """The latest processed Head Office day, or the latest on or before `day` (the Command Centre's day picker)."""
    cur = [DayUpload.is_current.is_(True)] + ([DayUpload.report_date <= day] if day else [])
    up = s.scalar(select(DayUpload).where(*cur).order_by(DayUpload.report_date.desc()))
    if up is None:
        return None
    ins = json.loads(up.insights)
    sm = ins["scopes"]["ALL"]["summary"]
    c = sm["counts"]
    trend = []
    for d in s.scalars(select(DayUpload).where(*cur).order_by(DayUpload.report_date.desc()).limit(TREND_DAYS)):
        t = json.loads(d.insights)["scopes"]["ALL"]["summary"]
        c2 = t["counts"]
        trend.append({"date": d.report_date.isoformat(), "attendance_pct": t["attendance_pct"], "absent": c2.get("ABSENT", 0),
                      "late": t.get("late", 0), "missing_punch": c2.get("MISSING_PUNCH", 0),
                      "present": c2.get("PRESENT", 0) + c2.get("ON_DUTY", 0) + c2.get("WFH", 0)})
    return {"source": M1_SOURCE, "date": up.report_date.isoformat(), "employees": sm["employees"], "tracked": sm["tracked"],
            "attendance_pct": sm["attendance_pct"], "present": c.get("PRESENT", 0), "absent": c.get("ABSENT", 0),
            "half_day": c.get("HALF_DAY", 0), "leave": c.get("LEAVE", 0), "on_duty": c.get("ON_DUTY", 0), "wfh": c.get("WFH", 0),
            "missing_punch": c.get("MISSING_PUNCH", 0), "late": sm["late"], "left_early": sm["left_early"],
            "week_off": c.get("WEEK_OFF", 0), "holiday": c.get("HOLIDAY", 0), "not_tracked": c.get("NOT_TRACKED", 0),
            "permission_file": bool(up.permission_path), "onduty_file": bool(up.onduty_path),
            "by_hod": sorted(({"name": h["name"], "employees": h["employees"], "attendance_pct": h["attendance_pct"]}
                              for h in ins.get("hods", [])), key=lambda h: (h["attendance_pct"] is None, h["attendance_pct"] or 0)),
            "trend": list(reversed(trend)), "reconciliation": _m1_reconciliation(s, up), **_m1_breakdowns(s, up)}


NO_LOCATION = "Not in Pocket HRMS"
NO_MANAGER = "Not set"


def _m1_breakdowns(s: Session, up: DayUpload) -> dict:
    """Attendance by location (Pocket HRMS employee master, joined by code) and by reporting manager (routing master),
    counted with the day's own Module 1 rules - the same attendance % as everywhere else in Module 1."""
    from collections import defaultdict

    from core.config import Rules
    from daily import analysis

    rules = Rules(**json.loads(up.rules))
    loc = {e.code: e.location for e in s.scalars(select(PocketEmployee))}
    by_loc: dict[str, Counter] = defaultdict(Counter)
    by_mgr: dict[str, Counter] = defaultdict(Counter)
    for code, status, mgr in s.execute(select(EmployeeDay.employee_code, EmployeeDay.status, EmployeeDay.reporting_manager)
                                       .where(EmployeeDay.upload_id == up.upload_id)):
        by_loc[loc.get(workforce.norm_code(code)) or NO_LOCATION][status] += 1
        by_mgr[(mgr or "").strip() or NO_MANAGER][status] += 1

    def rows(groups: dict[str, Counter]) -> list[dict]:
        out = []
        for name, c in groups.items():
            tracked = sum(c.values()) - sum(c[x] for x in analysis.UNCOUNTED)
            pct = round(100 * analysis._present_equivalent(c, rules) / tracked, 1) if tracked else None
            out.append({"name": name, "employees": sum(c.values()), "tracked": tracked, "attendance_pct": pct,
                        "absent": c["ABSENT"], "missing_punch": c["MISSING_PUNCH"]})
        return sorted(out, key=lambda r: (r["attendance_pct"] is None, r["attendance_pct"] or 0, r["name"]))
    return {"by_location": rows(by_loc) if loc else [], "location_source": "Pocket HRMS employee master" if loc else None,
            "by_manager": rows(by_mgr), "manager_source": "Module 1 routing master (reporting manager)"}


def _m1_reconciliation(s: Session, up: DayUpload) -> dict:
    from daily import reconcile
    p = reconcile.punches(s, up, list(s.scalars(select(EmployeeDay).where(EmployeeDay.upload_id == up.upload_id))))
    return {"available": p["available"], "differences": sum(v for k, v in p["counts"].items() if k != "MATCH"),
            "counts": p["counts"]}


def punch_summary(s: Session) -> dict | None:
    day = s.scalar(select(func.max(PocketAttendance.attendance_date)))
    if day is None:
        return None
    states = Counter(st for (st,) in s.execute(select(PocketAttendance.punch_state).where(PocketAttendance.attendance_date == day)))
    unmatched = s.scalar(select(func.count()).select_from(PocketAttendance).where(PocketAttendance.attendance_date == day,
                                                                                    PocketAttendance.is_matched.is_(False))) or 0
    return {"source": PUNCH_SOURCE, "date": day.isoformat(), "records": sum(states.values()), "both_punches": states.get("PUNCHED", 0),
            "single_punch": states.get("SINGLE_PUNCH_OUT_MISSING", 0) + states.get("SINGLE_PUNCH_IN_MISSING", 0),
            "no_punch": states.get("NO_PUNCH", 0), "unmatched": unmatched}


def sales_summary(s: Session, day: date | None = None) -> dict:
    """Field Sales = the Sales people who mark attendance in Bizom: the Sales people who sit in the Head Office and use
    Pocket HRMS (Command Centre settings) are counted with Head Office instead."""
    from daily.settings_store import get_command_centre_settings

    at_ho = {workforce.norm_code(c) for c in get_command_centre_settings(s)["pocket_sales_codes"]}
    workforce_n = sum(1 for p in workforce.people(s, category="Sales") if p.is_active and workforce.norm_code(p.code) not in at_ho)
    cur = [SalesDayUpload.is_current.is_(True)] + ([SalesDayUpload.report_date <= day] if day else [])
    ups = list(s.scalars(select(SalesDayUpload).where(*cur).order_by(SalesDayUpload.report_date.desc()).limit(TREND_DAYS)))
    up = ups[0] if ups else None
    out: dict = {"source": SALES_SOURCE, "sales_workforce_pocket": workforce_n, "sales_at_head_office": len(at_ho), "latest": None, "trend": []}
    if up is None:
        return out
    days = _bizom_days(s, ups, at_ho)
    for d in reversed(ups):
        t, tc, _ = days[d.upload_id]
        out["trend"].append({"date": d.report_date.isoformat(), "attendance_pct": t.get("attendance_pct"),
                             "present": tc.get("PRESENT", 0) + tc.get("LATE", 0), "absent": tc.get("ABSENT", 0),
                             "needs_checking": t.get("people_flagged", 0)})
    sm, c, people = days[up.upload_id]
    out["head_office_in_bizom"] = sm.get("head_office_in_bizom", 0)
    files = [{"report_id": rid, "name": label, "uploaded": bool(getattr(up, col))} for rid, col, label in BIZOM_REPORTS]
    from sales import pocket_match
    pm = pocket_match.for_upload(s, up.upload_id)                          # live: agrees with the Sync Centre
    out["latest"] = {"date": up.report_date.isoformat(), "people": people, "attendance_pct": sm.get("attendance_pct"),
                     "pocket_match": {"available": bool(pm.get("available")), "matched": pm.get("matched", 0),
                                      "unmatched": pm.get("unmatched", 0), "counts": pm.get("counts", {})},
                     "present": c.get("PRESENT", 0) + c.get("LATE", 0), "late": c.get("LATE", 0), "half_day": c.get("HALF_DAY", 0),
                     "absent": c.get("ABSENT", 0), "leave": c.get("LEAVE", 0), "week_off": c.get("WEEK_OFF", 0),
                     "needs_checking": sm.get("people_flagged", 0), "files": files, "complete": all(f["uploaded"] for f in files),
                     "missing_reports": [f["report_id"] for f in files if not f["uploaded"]]}
    return out


def _bizom_days(s: Session, ups: list, at_ho: set[str]) -> dict:
    """upload_id -> (summary, counts, people) of each Bizom day, without the Sales people who sit at the Head Office: they
    are counted with Head Office from Pocket HRMS, so a row of theirs in a Bizom export must not count in Field Sales too.
    Days without such a row keep their stored summary unchanged (nothing is written back)."""
    from sales import analysis, report

    out: dict = {}
    ids = [u.upload_id for u in ups]
    hits: dict[int, list] = {}
    if at_ho and ids:
        # first only the days that hold one of them (a short query), then those days' rows
        hit_ids = set(s.scalars(select(SalesEmployeeDay.upload_id).where(
            SalesEmployeeDay.upload_id.in_(ids), func.upper(func.trim(SalesEmployeeDay.code)).in_(sorted(at_ho)))))
        if hit_ids:
            for r in s.scalars(select(SalesEmployeeDay).where(SalesEmployeeDay.upload_id.in_(hit_ids))):
                hits.setdefault(r.upload_id, []).append(r)
    for u in ups:
        sm = json.loads(u.summary)
        rows = hits.get(u.upload_id, [])
        if not any(workforce.norm_code(r.code) in at_ho for r in rows):
            out[u.upload_id] = (sm, sm.get("counts", {}), u.people)
            continue
        keep = [r for r in rows if workforce.norm_code(r.code) not in at_ho]
        c = Counter(r.status for r in keep)
        sm = {**sm, "counts": {k: c.get(k, 0) for k in analysis.STATUS_LABEL}, "attendance_pct": report.pct_of(keep),
              "head_office_in_bizom": len(rows) - len(keep)}
        out[u.upload_id] = (sm, sm["counts"], len(keep))
    return out


def _run_dict(r: PocketSyncRun | None) -> dict | None:
    if r is None:
        return None
    secs = (ensure_utc(r.finished_at) - ensure_utc(r.started_at)).total_seconds() if r.finished_at and r.started_at else None
    return {"id": r.id, "sync_type": r.sync_type, "status": r.status, "started_at": _iso(r.started_at), "finished_at": _iso(r.finished_at),
            "seconds": round(secs, 1) if secs is not None else None, "fetched": r.records_fetched, "inserted": r.records_inserted,
            "updated": r.records_updated, "unchanged": r.records_unchanged,
            "rejected": r.partial_skipped + r.duplicates_skipped, "unmatched": r.unmatched_count,
            "error_kind": r.error_kind, "error": r.error_message, "triggered_by": r.triggered_by,
            "target_from": _iso(r.target_from), "target_to": _iso(r.target_to),
            "details": json.loads(r.details) if r.details else None}


def sync_status(s: Session, token_configured: bool) -> dict:
    from integrations.pockethrms.autosync import EMPLOYEES_EVERY_MINUTES, HOLIDAYS_EVERY_MINUTES

    out: dict = {"token_configured": token_configured, "schedule": f"every {SYNC_EVERY_MINUTES} min (automatic, in the web app)", "apis": {}}
    for t, label, every in (("EMPLOYEES", "Employee Master API", EMPLOYEES_EVERY_MINUTES), ("ATTENDANCE", "Attendance API", SYNC_EVERY_MINUTES),
                            ("DAY_STATUS", "Get Attendance API (day status)", SYNC_EVERY_MINUTES),
                            ("HOLIDAYS", "Get Holidays API", HOLIDAYS_EVERY_MINUTES),
                            ("REPORTING_LINES", "Get Employee Data API (reporting manager)", EMPLOYEES_EVERY_MINUTES),
                            ("LOOKUPS", "Categories & dropdown lists", HOLIDAYS_EVERY_MINUTES)):
        last = s.scalar(select(PocketSyncRun).where(PocketSyncRun.sync_type == t).order_by(PocketSyncRun.id.desc()))
        ok = s.scalar(select(PocketSyncRun).where(PocketSyncRun.sync_type == t, PocketSyncRun.status == "SUCCESS")
                      .order_by(PocketSyncRun.id.desc()))
        base = ensure_utc(ok.finished_at) if ok and ok.finished_at else None
        out["apis"][t.lower()] = {"label": label, "core": t in ("EMPLOYEES", "ATTENDANCE"), "last_run": _run_dict(last), "last_success": _run_dict(ok),
                                  "next_due": _iso(base + timedelta(minutes=every)) if base else None,
                                  "status": "NOT_SET_UP" if not token_configured and last is None else
                                            (last.status if last else "NEVER_RUN")}
    return out


def sync_history(s: Session, limit: int = 50) -> list[dict]:
    return [_run_dict(r) for r in s.scalars(select(PocketSyncRun).order_by(PocketSyncRun.id.desc()).limit(limit))]


def module_health(s: Session, m1: dict | None, sales: dict, sync: dict) -> list[dict]:
    daily = s.scalar(select(JobRun).where(JobRun.job == "DAILY").order_by(JobRun.id.desc()))
    pending_m1 = failed_m1 = 0
    if m1:
        st = Counter(x for (x,) in s.execute(select(MailItem.status).where(MailItem.report_date == date.fromisoformat(m1["date"]),
                                                                            ~MailItem.recipient_key.like("MONTHLY:%"))))
        pending_m1, failed_m1 = st.get("PENDING", 0), st.get("FAILED", 0)
    m1_status = "fail" if (daily and daily.status == "FAILED") or failed_m1 else "warn" if pending_m1 or m1 is None else "ok"
    m1_detail = (f"Latest day {m1['date']}; daily job {daily.status.lower() if daily else 'not run yet'}; "
                 f"{pending_m1} email(s) waiting, {failed_m1} failed") if m1 else "No day processed yet"
    sl = sales.get("latest")
    sjob = s.scalar(select(SalesJobRun).where(SalesJobRun.job == "DAILY").order_by(SalesJobRun.id.desc()))
    s_failed = 0
    if sl:
        s_failed = s.scalar(select(func.count()).select_from(SalesMailItem).where(
            SalesMailItem.report_date == date.fromisoformat(sl["date"]), SalesMailItem.status == "FAILED")) or 0
    m2_status = "fail" if s_failed or (sjob and sjob.status == "FAILED") else "warn" if (sl is None or not sl["complete"]) else "ok"
    m2_detail = (f"Latest day {sl['date']}; " + ("all three Bizom reports uploaded" if sl["complete"] else
                 "missing report(s) " + ", ".join(sl["missing_reports"])) + (f"; {s_failed} email(s) failed" if s_failed else "")) if sl \
        else "No Bizom day uploaded yet"
    apis = sync["apis"]
    states = {k: v["status"] for k, v in apis.items() if v.get("core", True)}
    extra_failed = [v["label"] for v in apis.values() if not v.get("core", True) and v["status"] == "FAILED"]
    if not sync["token_configured"]:
        m3_status, m3_detail = "warn", "Pocket HRMS token not configured on this server"
    elif "FAILED" in states.values():
        m3_status, m3_detail = "fail", "Last sync failed: " + ", ".join(k for k, v in states.items() if v == "FAILED")
    elif "NEVER_RUN" in states.values():
        m3_status, m3_detail = "warn", "Not synchronised yet"
    elif extra_failed:          # P11 endpoints: a failure is a warning (core syncs and Module 1 do not depend on them)
        m3_status, m3_detail = "warn", "Core syncs fine; failed: " + ", ".join(extra_failed)
    else:
        m3_status, m3_detail = "ok", "Employee master and attendance synchronised"
    return [
        {"module": "M1", "name": "Attendance Automation", "status": m1_status, "detail": m1_detail, "link": "/reports"},
        {"module": "M2", "name": "Sales Attendance", "status": m2_status, "detail": m2_detail, "link": "/sales/report"},
        {"module": "M3", "name": "Staff & Attendance", "status": m3_status, "detail": m3_detail, "link": "/api-mode"},
        {"module": "M4", "name": "Payroll Management", **_payroll_health(s), "link": "/payroll"},
    ]


def _payroll_health(s: Session) -> dict:
    """Module 4 state only (no salary figures: the Command Centre is open to every viewer)."""
    from database.models.payroll import PayrollEmployee, PayrollRun
    from payroll.policy import get_policy

    policy = get_policy(s)
    people = s.scalar(select(func.count()).select_from(PayrollEmployee).where(PayrollEmployee.is_active.is_(True))) or 0
    latest = s.scalar(select(PayrollRun).order_by(PayrollRun.month.desc()).limit(1))
    run = f"; latest run {latest.month} {latest.status.lower()}" if latest else ""
    if not people:
        return {"status": "pending", "detail": "Pending configuration: import the salary master"
                + ("" if policy.approved else "; payroll policy awaiting APIS approval")}
    if not policy.approved:
        return {"status": "pending", "detail": f"Payroll policy awaiting APIS approval (payslips stay draft){run}"}
    return {"status": "ok" if latest and latest.status == "LOCKED" else "warn", "detail": f"{people} employees in the salary master{run}"}


def attention(s: Session, m1: dict | None, punches: dict | None, sales: dict, sync: dict, conflicts: Counter) -> list[dict]:
    """What needs HR now. Deterministic rules only; each item says where the number comes from and why it is shown."""
    items: list[dict] = []

    def add(key, title, count, severity, source, rule, day, link):
        if count:
            items.append({"key": key, "title": title, "count": count, "severity": severity, "source": source, "rule": rule,
                          "date": day, "link": link})

    if m1:
        add("m1_absent", "Absent employees", m1["absent"], "warn", M1_SOURCE,
            "No punch with a shift assigned, no leave, permission or on-duty (Module 1 counting rules)", m1["date"],
            f"/reports?from={m1['date']}&to={m1['date']}&status=ABSENT")
        add("m1_missing_punch", "Missing punches to regularise", m1["missing_punch"], "warn", M1_SOURCE,
            "Exactly one punch recorded", m1["date"], f"/reports?from={m1['date']}&to={m1['date']}&status=MISSING_PUNCH")
        add("m1_late", "Late arrivals", m1["late"], "info", M1_SOURCE, "First punch after the latest allowed punch-in (Settings)",
            m1["date"], f"/reports?from={m1['date']}&to={m1['date']}&status=LATE")
        rc = m1.get("reconciliation") or {}
        if rc.get("available"):
            add("m1_punch_differences", "Punches differ from the Pocket HRMS API", rc["differences"], "info", M1_SOURCE + " + Pocket HRMS",
                "Uploaded file's first / last punch compared with the Pocket HRMS attendance API (no effect on counting)",
                m1["date"], f"/reports?from={m1['date']}&to={m1['date']}")
        if not m1["permission_file"]:
            add("m1_permission", "Permission Report not uploaded", 1, "warn", M1_SOURCE,
                "Without it late arrivals cannot be excused", m1["date"], "/upload")
    if punches:
        add("pocket_single_punch", "Single punches in Pocket HRMS", punches["single_punch"], "info", PUNCH_SOURCE,
            "In or out punch shown as unswiped / missing", punches["date"], "/api-mode")
        add("pocket_unmatched", "Attendance without an employee record", punches["unmatched"], "fail", PUNCH_SOURCE,
            "Employee code not in the Pocket HRMS employee master", punches["date"], "/api-mode")
    sl = sales.get("latest")
    if sl:
        add("bizom_incomplete", "Bizom reports missing", len(sl["missing_reports"]), "fail", SALES_SOURCE,
            "All three reports (20447, 4218, 6472) are required for a complete day: missing " + ", ".join(sl["missing_reports"]),
            sl["date"], "/sales/upload")
        add("sales_needs_checking", "Sales days that need checking", sl["needs_checking"], "info", SALES_SOURCE,
            "At least one warning sign with its evidence (Module 2 rules)", sl["date"], f"/sales/cases")
        pmc = sl["pocket_match"]
        if pmc["available"]:
            add("sales_pocket_unmatched", "Sales employees not matched to Pocket HRMS", pmc["unmatched"], "fail", SALES_SOURCE + " + Pocket HRMS",
                "Bizom employee code not in Pocket HRMS, not active there, or not in the Sales category", sl["date"],
                f"/sales/report?start={sl['date']}&end={sl['date']}")
        add("sales_absent", "Sales employees absent", sl["absent"], "warn", SALES_SOURCE,
            "Not marked in Bizom, or marked absent without a leave reason", sl["date"], f"/sales/cases?start={sl['date']}&end={sl['date']}")
    labels = {"NOT_IN_POCKET": "Employees in a local master but not in Pocket HRMS", "STATUS": "Status differs from Pocket HRMS",
              "NAME": "Name differs from Pocket HRMS", "DEPARTMENT": "Department differs from Pocket HRMS",
              "HOD": "HOD differs between the routing master and Pocket HRMS",
              "DUPLICATE_CODE": "Duplicate employee codes in Pocket HRMS", "MISSING_FROM_POCKET": "No longer returned by Pocket HRMS",
              "SAME_PERSON": "Possible duplicate employees in Pocket HRMS", "PLACEHOLDER": "Test or candidate records counted as staff",
              "SPELLING": "Names spelt more than one way in Pocket HRMS", "LOOK_ALIKE": "Names that may be typos of each other"}
    rules = {"SAME_PERSON": "Two active records with the same name and joining date", "PLACEHOLDER": "Active record named Admin or Test, or a CAND- code",
             "SPELLING": "Same location, department or HOD apart from case, spaces, punctuation or a known misspelling",
             "LOOK_ALIKE": "Location, department or HOD names of 8+ letters, one or two letters apart"}
    for kind, n in conflicts.items():
        add(f"conflict_{kind.lower()}", labels.get(kind, kind), n,
            "fail" if kind in ("DUPLICATE_CODE", "STATUS", "SAME_PERSON") else "info" if kind in ("SPELLING", "LOOK_ALIKE") else "warn",
            "Workforce data check (Pocket HRMS vs local masters)" if kind not in rules else "Data check (Pocket HRMS employee master)",
            rules.get(kind, "Compared by employee code"), None, f"/command-centre?conflict={kind}")
    for key, api in sync["apis"].items():
        if api["status"] == "FAILED":
            run = api["last_run"] or {}
            add(f"sync_{key}", f"{api['label']} sync failed", 1, "fail" if api.get("core", True) else "warn", "Pocket HRMS sync log", run.get("error_kind") or "error",
                (run.get("started_at") or "")[:10] or None, "/api-mode")
    from security import bootstrap
    left = bootstrap.leftover(s)
    add("security_bootstrap", "Bootstrap sign-in not closed", len(left), "warn", "Security check", " ".join(left), None, None)
    order = {"fail": 0, "warn": 1, "info": 2}
    return sorted(items, key=lambda i: (order[i["severity"]], -i["count"]))


STALE_SYNC_HOURS = 2           # the sync runs every 10 minutes; older than this means it is behind
DEAD_SYNC_HOURS = 24           # older than this: the scheduled task is not running at all


def _age_hours(iso: str | None, now: datetime) -> float | None:
    return (now - datetime.fromisoformat(iso)).total_seconds() / 3600 if iso else None


def pipeline(s: Session, m1: dict | None, sales: dict, sync: dict, today: date) -> list[dict]:
    """The morning run, stage by stage: what happened last, whether it is OK, and the one step that moves it on.
    `action` names an entry of ACTIONS in frontend/src/pages/CommandCentrePage.tsx (same endpoint, same permission);
    `link` is the page that finishes it."""
    from daily import apimode
    from daily import mail as m1_mail
    from database.models.daily import MonthlySummary
    from sales import mail as m2_mail

    now = now_utc()
    stages: list[dict] = []

    # 1. Pocket HRMS sync (employee master, attendance, day status): judged by the oldest of the three
    apis = sync["apis"]
    core = [apis[k] for k in ("employees", "attendance", "day_status") if k in apis]
    oks = [a["last_success"]["finished_at"] for a in core if a["last_success"] and a["last_success"]["finished_at"]]
    last_ok = min(oks) if oks and len(oks) == len(core) else None
    age = _age_hours(last_ok, now)
    failed = [a["label"] for a in core if a["status"] == "FAILED"]
    if not sync["token_configured"]:
        st, detail = "pending", "Pocket HRMS token is not set on the server"
    elif failed:
        st, detail = "fail", "Last run failed: " + ", ".join(failed)
    elif age is None:
        st, detail = "warn", "Not synchronised yet"
    elif age > DEAD_SYNC_HOURS:
        st, detail = "fail", f"No sync for {int(age // 24)} day(s): the automatic sync is not running"
    elif age > STALE_SYNC_HOURS:
        st, detail = "warn", f"Last sync {int(age)} hours ago (it should run every {SYNC_EVERY_MINUTES} min)"
    else:
        st, detail = "ok", "Up to date"
    stages.append({"key": "sync", "name": "Pocket HRMS sync", "status": st, "detail": detail, "at": last_ok,
                   "action": "pocket_sync_all", "action_label": "Sync now", "link": "/api-mode"})

    # 2. Head Office daily job
    job = s.scalar(select(JobRun).where(JobRun.job == "DAILY").order_by(JobRun.id.desc()))
    api_on = apimode.is_on(s)
    if job is None:
        st, detail = "warn", "Not run yet"
    elif job.status == "FAILED":
        st, detail = "fail", (job.error or "Failed")[:240]
        if not api_on and "inbox" in (job.error or "").lower():
            detail = (f"{job.target}: no Attendance Summary file in the inbox. Switch on API mode and the job reads "
                      "Pocket HRMS instead of waiting for a file.")
    else:
        st, detail = ("ok" if job.status == "SUCCESS" else "warn"), f"{job.target}: {job.status.lower()}"
    stages.append({"key": "ho_job", "name": "Head Office daily job", "status": st, "detail": detail,
                   "at": _iso(job.started_at) if job else None, "api_mode": api_on,
                   "action": "ho_daily_job", "action_label": "Run daily job", "link": "/automation" if api_on else "/api-mode"})

    # 3. Manager emails waiting for approval (both sides, every day; month-end mails are counted on their own pages)
    def waiting(model, pending) -> tuple[int, date | None]:
        rows = list(s.execute(select(model.report_date, func.count()).where(model.status.in_(pending),
                                                                            ~model.recipient_key.like("MONTHLY:%"))
                              .group_by(model.report_date)))
        return sum(n for _, n in rows), min((d for d, _ in rows), default=None)
    ho_n, ho_oldest = waiting(MailItem, (m1_mail.PENDING, m1_mail.TEST_SENT))
    fs_n, fs_oldest = waiting(SalesMailItem, (m2_mail.PENDING, m2_mail.TEST_SENT))
    total = ho_n + fs_n
    oldest = min((d for d in (ho_oldest, fs_oldest) if d), default=None)
    stages.append({"key": "emails", "name": "Manager emails", "status": "warn" if total else "ok",
                   "detail": (f"{total} waiting for approval (Head Office {ho_n}, Field Sales {fs_n})"
                              + (f", oldest {oldest:%d-%b-%Y}" if oldest else "")) if total else "Nothing waiting",
                   "count": total, "ho": ho_n, "fs": fs_n, "oldest": _iso(oldest), "at": None,
                   "action": None, "action_label": "Review emails", "link": "/sales/mail" if fs_n and not ho_n else "/mail"})

    # 4. Field Sales (Bizom files: no API, uploaded by HR)
    sl = sales.get("latest")
    if sl is None:
        st, detail = "warn", "No Bizom day uploaded yet"
    else:
        lag = (today - date.fromisoformat(sl["date"])).days
        if not sl["complete"]:
            st, detail = "fail", f"{sl['date']}: missing report(s) " + ", ".join(sl["missing_reports"])
        elif lag > 2:
            st, detail = "warn", f"Latest Bizom day is {lag} days old"
        else:
            st, detail = "ok", "All three Bizom reports are in"
    stages.append({"key": "sales", "name": "Field Sales (Bizom)", "status": st, "detail": detail,
                   "at": None, "day": sl["date"] if sl else None, "action": None, "action_label": "Upload Bizom files",
                   "link": "/sales/upload"})

    # 5. Head Office month-end for the previous month
    prev = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    ms = s.scalar(select(MonthlySummary).where(MonthlySummary.month == prev))
    if ms is not None:
        st, detail = "ok", f"{prev}: {ms.status.lower()}"
    elif today.day <= 3:
        st, detail = "pending", f"{prev}: prepared in the first days of the month"
    else:
        st, detail = "warn", f"{prev}: month-end reports not prepared yet"
    stages.append({"key": "month", "name": "Month-end", "status": st, "detail": detail, "month": prev, "at": None,
                   "action": None if ms else "ho_month_end", "action_label": "Prepare month-end", "link": "/automation"})
    return stages


def available_days(s: Session, limit: int = 62) -> dict:
    """Processed days for the day picker, newest first."""
    ho = [d.isoformat() for (d,) in s.execute(select(DayUpload.report_date).where(DayUpload.is_current.is_(True))
                                               .order_by(DayUpload.report_date.desc()).limit(limit))]
    fs = [d.isoformat() for (d,) in s.execute(select(SalesDayUpload.report_date).where(SalesDayUpload.is_current.is_(True))
                                               .order_by(SalesDayUpload.report_date.desc()).limit(limit))]
    return {"ho": ho, "sales": fs}


def summary(s: Session, token_configured: bool, day: date | None = None, today: date | None = None,
            sales_day: date | None = None) -> dict:
    from core.timeutils import today_ist

    m1 = m1_attendance(s, day)
    punches = punch_summary(s)
    sales = sales_summary(s, sales_day or day)
    sync = sync_status(s, token_configured)
    conflicts = Counter(c.kind for c in workforce.conflicts(s)) + Counter(r["kind"] for r in data_checks(s))
    return {"generated_at": now_utc().isoformat(), "product": "APIS HR Command Centre", "workforce": workforce_summary(s),
            "attendance": m1, "punches": punches, "sales": sales, "sync": sync,
            "data_health": {"conflicts": dict(conflicts), "conflicts_total": sum(conflicts.values()),
                            "bizom_complete": (sales.get("latest") or {}).get("complete")},
            "modules": module_health(s, m1, sales, sync), "attention": attention(s, m1, punches, sales, sync, conflicts),
            "pipeline": pipeline(s, m1, sales, sync, today or today_ist()), "days": available_days(s),
            "selected_day": _iso(day)}


def conflict_list(s: Session, kind: str | None = None) -> list[dict]:
    rows = [{"code": c.code, "kind": c.kind, "detail": c.detail, "sources": list(c.sources)} for c in workforce.conflicts(s)]
    return [r for r in rows + data_checks(s) if kind is None or r["kind"] == kind]


PLACEHOLDER_NAMES = {"ADMIN", "TEST"}


def data_checks(s: Session) -> list[dict]:
    """Duplicates inside the Pocket HRMS employee master that make people count twice or groups split. Read-only: nothing is
    hidden or merged in the data; HR fixes the record in Pocket HRMS.
      SAME_PERSON  two active records with the same name and the same joining date
      PLACEHOLDER  an active record named or coded Admin / Test, or a candidate code (CAND-...), counted as staff
      SPELLING     one location, department or HOD spelt more than one way (case, spaces, punctuation, known misspellings)
      LOOK_ALIKE   two such names of 8+ letters one or two letters apart (maybe a typo; not merged)"""
    from collections import defaultdict

    from command_centre.live import canon

    active = [e for e in s.scalars(select(PocketEmployee).order_by(PocketEmployee.code)) if e.is_active and e.missing_since is None]
    rows: list[dict] = []
    same: dict[tuple, list[PocketEmployee]] = defaultdict(list)
    for e in active:
        if e.name and e.date_of_joining:
            same[(canon(e.name), e.date_of_joining)].append(e)
    for group in same.values():
        if len(group) > 1:
            for e in group:
                others = ", ".join(o.code for o in group if o is not e)
                rows.append({"code": e.code, "kind": "SAME_PERSON", "sources": ["POCKET_HRMS"],
                             "detail": f"{e.name}, joined {e.date_of_joining.isoformat()}, {e.category or 'no category'}: same name and "
                                       f"joining date as {others}. If it is one person, deactivate the extra record in Pocket HRMS."})
    for e in active:
        if canon(e.name) in PLACEHOLDER_NAMES or canon(e.code) in PLACEHOLDER_NAMES or e.code.upper().startswith("CAND"):
            rows.append({"code": e.code, "kind": "PLACEHOLDER", "sources": ["POCKET_HRMS"],
                         "detail": f"{e.name} ({e.category or 'no category'}) looks like a test, admin or candidate record but is "
                                   "active, so it is counted as staff."})
    for label, attr in (("Location", "location"), ("Department", "department"), ("HOD", "hod_name")):
        spell: dict[str, Counter] = defaultdict(Counter)
        for e in active:
            v = (getattr(e, attr) or "").strip()
            if v:
                spell[canon(v)][v] += 1
        for variants in spell.values():
            if len(variants) > 1:
                rows.append({"code": "-", "kind": "SPELLING", "sources": ["POCKET_HRMS"],
                             "detail": f"{label} spelt {len(variants)} ways: "
                                       + ", ".join(f"{k} ({n})" for k, n in variants.most_common())
                                       + ". The Command Centre counts them as one; correct the spelling in Pocket HRMS."})
        names = sorted(spell)
        for i, a in enumerate(names):                  # one or two letters apart: maybe a typo, counted separately
            for b in names[i + 1:]:
                if min(len(a), len(b)) >= LOOK_ALIKE_MIN and _distance(a, b) <= 2:
                    va, vb = spell[a].most_common(1)[0], spell[b].most_common(1)[0]
                    rows.append({"code": "-", "kind": "LOOK_ALIKE", "sources": ["POCKET_HRMS"],
                                 "detail": f"{label}: {va[0]} ({sum(spell[a].values())}) and {vb[0]} ({sum(spell[b].values())}) "
                                           "differ by one or two letters. If they are the same, correct it in Pocket HRMS; "
                                           "until then they are counted separately."})
    return rows


LOOK_ALIKE_MIN = 8      # shorter names (JAIPUR / RAIPUR, PATNA / SATNA) are often different places


def _distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


MAX_RANGE_DAYS = 92


def _avg(values: list, digits: int = 1) -> float | None:
    v = [x for x in values if isinstance(x, (int, float))]
    return round(sum(v) / len(v), digits) if v else None


def _m1_rows(s: Session, start: date, end: date) -> list[dict]:
    rows = []
    for up in s.scalars(select(DayUpload).where(DayUpload.is_current.is_(True), DayUpload.report_date.between(start, end))
                        .order_by(DayUpload.report_date)):
        sm = json.loads(up.insights)["scopes"]["ALL"]["summary"]
        c = sm["counts"]
        rows.append({"date": up.report_date.isoformat(), "employees": sm["employees"], "attendance_pct": sm["attendance_pct"],
                     "present": c.get("PRESENT", 0) + c.get("ON_DUTY", 0) + c.get("WFH", 0), "absent": c.get("ABSENT", 0),
                     "missing_punch": c.get("MISSING_PUNCH", 0), "late": sm.get("late", 0),
                     "half_day_leave": c.get("HALF_DAY", 0) + c.get("LEAVE", 0)})
    return rows


def _sales_rows(s: Session, start: date, end: date) -> list[dict]:
    from daily.settings_store import get_command_centre_settings

    at_ho = {workforce.norm_code(c) for c in get_command_centre_settings(s)["pocket_sales_codes"]}
    ups = list(s.scalars(select(SalesDayUpload).where(SalesDayUpload.is_current.is_(True), SalesDayUpload.report_date.between(start, end))
                         .order_by(SalesDayUpload.report_date)))
    days = _bizom_days(s, ups, at_ho)
    rows = []
    for up in ups:
        sm, c, people = days[up.upload_id]
        rows.append({"date": up.report_date.isoformat(), "employees": people, "attendance_pct": sm.get("attendance_pct"),
                     "present": c.get("PRESENT", 0) + c.get("LATE", 0), "absent": c.get("ABSENT", 0), "late": c.get("LATE", 0),
                     "half_day_leave": c.get("HALF_DAY", 0) + c.get("LEAVE", 0), "needs_checking": sm.get("people_flagged", 0),
                     "complete": all(bool(getattr(up, col)) for _, col, _ in BIZOM_REPORTS)})
    return rows


def _range_summary(rows: list[dict]) -> dict:
    keys = ("present", "absent", "late", "missing_punch", "half_day_leave", "needs_checking")
    return {"days": len(rows), "attendance_pct": _avg([r["attendance_pct"] for r in rows]),
            **{f"{k}_per_day": _avg([r[k] for r in rows if k in r]) for k in keys},
            "complete_days": sum(1 for r in rows if r.get("complete"))}


def module_history(s: Session, module: str, start: date, end: date) -> dict:
    """Processed days over a range: Module 1 (Head Office, uploaded file) or Module 2 (Field Sales, Bizom reports),
    with averages per day against the same-length period before it. Days with no processed upload are left out."""
    fetch = _m1_rows if module == "ho" else _sales_rows
    rows = fetch(s, start, end)
    length = (end - start).days + 1
    p_start, p_end = start - timedelta(days=length), start - timedelta(days=1)
    return {"source": M1_SOURCE if module == "ho" else SALES_SOURCE, "module": module, "from": start.isoformat(), "to": end.isoformat(),
            "days": rows, "summary": _range_summary(rows),
            "previous": {"from": p_start.isoformat(), "to": p_end.isoformat(), **_range_summary(fetch(s, p_start, p_end))}}
