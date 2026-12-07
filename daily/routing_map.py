"""Routing master: who receives whose attendance, for one module, built live from the staff lists and settings.

The same shape for both modules (HR's "Email Routing" document): the module at a glance, the routing rules in the order
they are applied with how many people each one decides, every recipient (To / CC / BCC) with every person in their
email, the people in no email and why, and the records HR has to fix. Read only: nothing here changes routing.

Head Office (Module 1) uses daily.routing, exactly as the daily and month-end emails do.
Field Sales (Module 2) uses sales.routing on the active staff in scope, exactly as the Field Sales emails do.
"""

from __future__ import annotations

from collections import Counter
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.config import Settings
from daily import employees as emp
from daily import routing
from daily.settings_store import get_email_settings, get_rules

# Module 1 rules in the order daily.routing._route applies them; `key` says which routes each rule decides.
HO_RULES = (
    ("recorded", "Routing issue recorded on the employee (for example two HOD emails)", "Held for HR, never sent to an assumed person."),
    ("director", "No HOD and no Sub split ID", "Director report."),
    ("sub_split", "One valid Sub split ID (team lead email)", "The team lead gets the person; the HOD also gets them in a department summary."),
    ("bad_sub_split", "Sub split ID filled but invalid, or several emails", "Held for HR."),
    ("hod", "No Sub split ID, one HOD email", "The HOD gets the person."),
    ("bad_hod", "Several HOD emails, or an HOD name without an email", "Held for HR."),
)
_SUB_ISSUES = ("INVALID_SUB_SPLIT_EMAIL", "MULTIPLE_SUB_SPLIT_EMAILS")
_HOD_ISSUES = ("HOD_EMAIL_CONFLICT (two HOD emails)", "NO_HOD_EMAIL")


def _ho_rule(r: routing.Route) -> str:
    if r.rule == "No HOD: Director":
        return "director"
    if r.rule == "Sub split ID":
        return "sub_split"
    if r.rule == "No Sub split ID: HOD":
        return "hod"
    if r.issue in _SUB_ISSUES:
        return "bad_sub_split"
    if r.issue in _HOD_ISSUES:
        return "bad_hod"
    return "recorded"


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _on_off(on: bool) -> str:
    return "on" if on else "off"


def head_office(session: Session, settings: Settings, today: date) -> dict:
    cfg = get_email_settings(session, settings)
    rules = get_rules(session, settings)
    everyone = emp.list_all(session)
    by_code = {e.code: e for e in everyone}
    rs = routing.routes(session, today)
    recs = routing.recipients(session, cfg, today, rs)
    bcc = sorted({a.strip().lower() for a in cfg.always_bcc if a.strip()})
    per_rule = Counter(_ho_rule(r) for r in rs)

    def person(r: routing.Route, rec_key: str) -> dict:
        e = by_code.get(r.code)
        notes = []
        if r.rule == "Sub split ID":
            notes.append(f"Team: {r.team}" if r.team else "Through the Sub split ID")
        if rec_key in r.also_to:
            notes.append("Also to this recipient")
        elif r.also_to:
            notes.append(f"Also to {', '.join(r.also_to)}")
        if e is not None and e.status == emp.LEFT and e.exit_date:
            notes.append(f"Left, routed until {e.exit_date.isoformat()}")
        return {"code": r.code, "name": r.name, "group": r.department, "head": r.hod, "joined": _iso(e.date_of_joining if e else None),
                "notes": "; ".join(notes)}

    recipients, in_email = [], set()
    for rec in recs:
        people = {r.code: r for r in rec.team} | {r.code: r for r in rec.summary}
        if rec.status == "OK":
            in_email |= set(people)
        recipients.append({
            "key": rec.key, "name": rec.name, "role": rec.role, "to": rec.to, "cc": rec.cc,
            "bcc": [a for a in bcc if a not in rec.to], "status": rec.status, "note": rec.note,
            "people": [person(r, rec.key) for r in sorted(people.values(), key=lambda x: (x.department, x.name))],
        })

    not_in = []
    for r in rs:
        if r.code in in_email:
            continue
        if r.detail_to == routing.DIRECTOR:
            why = "No HOD: goes to the Director report" + ("" if cfg.director_report else ", which is switched off")
        elif r.detail_to == routing.HR:
            why = f"Held for HR ({r.issue or 'routing issue'})" + ("" if cfg.hr_exceptions else "; the HR email is switched off")
        else:
            why = "Their recipient is switched off or held"
        not_in.append({"code": r.code, "name": r.name, "group": r.department, "reason": why})
    routed = {r.code for r in rs}
    for e in everyone:
        if e.code not in routed and e.status == emp.LEFT:
            not_in.append({"code": e.code, "name": e.name, "group": e.department or "", "reason": f"Left on {_iso(e.exit_date) or 'an unknown date'}"})

    to_fix = [{"code": r.code, "name": r.name, "issue": (r.issue or "HELD").split(" ")[0], "detail": f"{r.rule}: {r.issue or 'routing issue'}"}
              for r in rs if r.detail_to == routing.HR]
    to_fix += [{"code": "", "name": rec["name"], "issue": "RECIPIENT_HELD", "detail": rec["note"] or "Held"}
               for rec in recipients if rec["status"] == "HELD"]

    recipients_ok = sum(1 for x in recipients if x["status"] == "OK")
    return {
        "module": "HO",
        "glance": {
            "staff_active": sum(1 for e in everyone if e.status != emp.LEFT),
            "staff_left": sum(1 for e in everyone if e.status == emp.LEFT),
            "recipients": recipients_ok,
            "emails_per_day": recipients_ok,
            "who_gets_email": "Each HOD (HOD email in the employee master); a team lead when the Sub split ID is set",
            "daily_subject": f"{cfg.subject_prefix} | date | recipient name",
            "monthly_subject": "Monthly Attendance | month | recipient name",
            "always_cc": sorted({a.strip().lower() for a in cfg.always_cc if a.strip()}),
            "always_bcc": bcc,
            "director_email": _on_off(cfg.director_report),
            "hr_email": _on_off(cfg.hr_exceptions),
            "mode": cfg.mode,
            "approval_required": cfg.approval_required,
            "auto_send": cfg.auto_send,
            "waits_for": "the Permission Report" if cfg.wait_for_permission else None,
            "sender": cfg.sender,
        },
        "rules": [{"n": i + 1, "key": k, "rule": rule, "result": result + (" Switched off now, so these people are in no email."
                                                                         if k == "director" and not cfg.director_report else ""),
                   "people": per_rule.get(k, 0)} for i, (k, rule, result) in enumerate(HO_RULES)],
        "notes": [
            "The first rule that matches decides the route. Employees are matched on EMP_CODE, never on names.",
            "One email per address per day: a team lead who is also an HOD gets one combined email.",
            "Also to: a person can be added to a second recipient's email.",
            "Left employees are routed only up to their exit date.",
            "Attendance codes not in the employee master go to HR's exception list.",
        ],
        "counting": [
            {"label": "Excluded codes", "value": ", ".join(rules.exclude_codes) or "none"},
            {"label": "Out-of-scope categories", "value": ", ".join(rules.out_of_scope_categories) or "none"},
            {"label": "Always counted present", "value": ", ".join(rules.always_present_codes) or "none"},
        ],
        "recipients": recipients,
        "not_in_email": not_in,
        "to_fix": to_fix,
        "change": [
            {"what": "Who reports to whom", "where": "Edit the HOD, HOD email, Sub split ID or Also to of an employee below, or import the employee master again"},
            {"what": "Stop one recipient", "where": "Settings, Routing: switch the recipient off or set a date range", "link": "/settings"},
            {"what": "Leave someone out", "where": "Settings, Counting rules: excluded codes", "link": "/settings"},
            {"what": "CC / BCC", "where": "Settings, Email: Always CC / Always BCC", "link": "/settings"},
            {"what": "Director / HR emails", "where": "Settings, Email switches", "link": "/settings"},
        ],
    }


def field_sales(session: Session, today: date) -> dict:
    from database.models.sales import SalesEmployee
    from sales import analysis
    from sales import routing as srouting
    from sales.config import get_email
    from sales.config import get_rules as sales_rules

    rules, cfg = sales_rules(session), get_email(session)
    staff = {e.code: e for e in session.scalars(select(SalesEmployee))}
    active = {c: e for c, e in staff.items() if e.status == "ACTIVE"}

    def why_out(c: str, e) -> str | None:
        if analysis._match(rules.exclude_codes, c):
            return "Excluded code (Field Sales settings)"
        if not rules.include_promoters and analysis.is_promoter(c, e.designation, rules):
            return "Promoter (not included)"
        return None

    scope = {c: e for c, e in active.items() if why_out(c, e) is None}
    recs = srouting.recipients(set(scope), scope, cfg, hr_always=False)
    bcc = sorted({a.strip().lower() for a in cfg.always_bcc if a.strip()})
    levels = [srouting.LEVELS[x] for x in cfg.levels]

    def person(c: str) -> dict:
        e = scope[c]
        return {"code": c, "name": srouting.title(e.name), "group": " · ".join(x for x in (e.designation, e.zone) if x),
                "head": srouting.title(e.hod_name), "joined": _iso(e.date_of_joining), "notes": ""}

    recipients, in_email = [], set()
    for r in recs:
        if r.view != "team":                     # Director / HR: company-wide, listed without everyone in them
            recipients.append({"key": r.key, "name": r.name, "role": r.role, "to": r.to, "cc": r.cc, "bcc": [a for a in bcc if a not in r.to and a not in r.cc],
                               "status": "HELD" if r.status == "HELD" else "OK", "note": r.note or "Whole company", "people": []})
            continue
        codes = r.detail or r.codes
        in_email |= codes
        recipients.append({"key": r.key, "name": r.name, "role": r.role, "to": r.to, "cc": r.cc, "bcc": [a for a in bcc if a not in r.to and a not in r.cc],
                           "status": "OK", "note": None,
                           "people": [person(c) for c in sorted(codes, key=lambda x: (scope[x].zone or "", srouting.title(scope[x].name)))]})

    issues = srouting.exceptions(set(scope), scope)
    flagged = {x["code"] for x in issues if x["code"]}
    not_in = [{"code": c, "name": srouting.title(e.name), "group": e.designation or "", "reason": why_out(c, e)}
              for c, e in sorted(active.items()) if why_out(c, e)]
    not_in += [{"code": c, "name": srouting.title(e.name), "group": e.designation or "",
                "reason": "Routing problem, listed for HR" if c in flagged else "No reporting email at the levels that get an email"}
               for c, e in sorted(scope.items()) if c not in in_email]
    to_fix = [{"code": x["code"], "name": x["name"], "issue": x["issue"], "detail": x["detail"]} for x in issues]
    to_fix += [{"code": "", "name": x["name"], "issue": "RECIPIENT_HELD", "detail": x["note"] or "Held"}
               for x in recipients if x["status"] == "HELD"]
    team_recs = [x for x in recipients if x["people"]]
    return {
        "module": "FS",
        "glance": {
            "staff_active": len(active),
            "staff_left": sum(1 for e in staff.values() if e.status != "ACTIVE"),
            "recipients": len(team_recs),
            "emails_per_day": sum(1 for x in recipients if x["status"] == "OK"),
            "who_gets_email": f"Levels that get an email: {', '.join(levels) or 'none'}",
            "daily_subject": "Daily Attendance | date | recipient name",
            "monthly_subject": "Field Sales Monthly Attendance | month | recipient name",
            "always_cc": sorted({a.strip().lower() for a in cfg.always_cc if a.strip()}),
            "always_bcc": bcc,
            "director_email": _on_off(cfg.director_email),
            "hr_email": _on_off(cfg.hr_email),
            "mode": cfg.mode,
            "approval_required": cfg.approval_required,
            "auto_send": cfg.auto_send,
            "waits_for": None,
            "sender": None,
        },
        "rules": [
            {"n": 1, "key": "scope", "rule": "Who is counted", "result": "Active staff on the staff list, not excluded and not promoters.",
             "people": len(scope)},
            {"n": 2, "key": "excluded", "rule": "Excluded codes and promoters",
             "result": f"Left out: {', '.join(rules.exclude_codes) or 'no excluded codes'}"
                       + ("; promoters included" if rules.include_promoters else "; promoters not included"),
             "people": len(active) - len(scope)},
            {"n": 3, "key": "levels", "rule": "Levels that get an email", "result": f"{', '.join(levels) or 'none'}. Each gets one email for their own people.",
             "people": len(in_email)},
            {"n": 4, "key": "one_email", "rule": "One email per address",
             "result": "Someone who is at two levels gets one email, named by their highest level.", "people": len(team_recs)},
            {"n": 5, "key": "never_guess", "rule": "Never routed by guess",
             "result": "Not on the staff list, no Sub split ID, a manager inside their own team, or one team head with different HODs: listed for HR.",
             "people": len(flagged)},
        ],
        "notes": [
            "Employees are matched on EMP_CODE, never on names.",
            "Names in emails come from the staff list in title case; when the name does not match the address it is taken from the address.",
            "People already reported by Module 1 are left out with excluded codes, so nobody is reported twice.",
            *([f"Own CC list, used instead of Always CC, for {len(cfg.recipient_cc)} recipient{'' if len(cfg.recipient_cc) == 1 else 's'}."]
              if cfg.recipient_cc else []),
            *([f"Never sent a Field Sales email: {len(cfg.never_recipients)} address{'' if len(cfg.never_recipients) == 1 else 'es'};"
               " their people go to the next level that gets an email."] if cfg.never_recipients else []),
            ("Every email ends with a query contact line." if cfg.query_contact else "No query contact line is set for the emails."),
        ],
        "counting": [
            {"label": "Excluded codes", "value": ", ".join(rules.exclude_codes) or "none"},
            {"label": "Promoters", "value": "included" if rules.include_promoters else f"not included ({', '.join(rules.promoter_codes)})"},
        ],
        "recipients": recipients,
        "not_in_email": not_in,
        "to_fix": to_fix,
        "change": [
            {"what": "Who reports to whom", "where": "The reporting levels (Sub split ID and above) on HR's Field Sales staff list"},
            {"what": "Levels that get an email", "where": "Field Sales settings", "link": "/sales/settings"},
            {"what": "Leave someone out", "where": "Field Sales settings, Counting: excluded codes", "link": "/sales/settings"},
            {"what": "CC / BCC", "where": "Field Sales settings: Always CC, CC for one recipient, Always BCC", "link": "/sales/settings"},
            {"what": "Never email an address, query contact", "where": "Field Sales settings, Email", "link": "/sales/settings"},
            {"what": "Director / HR emails", "where": "Field Sales settings switches", "link": "/sales/settings"},
        ],
    }



def build(session: Session, settings: Settings, module: str, today: date) -> dict:
    return head_office(session, settings, today) if module == "HO" else field_sales(session, today)
