"""Head Office routing master from Pocket HRMS: the employees come from the API and are mapped automatically.

Pocket HRMS is the source of the staff list. Every employee of the Module 1 categories (API mode's categories, else
Head Office and Plant) is kept in the routing master (hr.employee):
  * new in Pocket HRMS -> added (source POCKET);
  * API_FIELDS (name, department, date of joining, HOD, reporting manager): when Pocket HRMS gives a value it wins, and the
    Routing master shows the field read-only; when it gives none, HR's value is kept and HR can edit it;
  * no longer active in Pocket HRMS -> marked Left (last working date, else resignation date, else the day it went
    missing, else today); active again -> restored.
Pocket HRMS never gives the HOD email, the Sub split ID (team-lead email), "Also send to" or a routing issue: those stay
HR's, edited in the Routing master. A HOD email is filled only from the routing master's own HOD list, and only when the
HOD name has exactly one email there (daily.employees.update does that when the HOD name changes).
Employees HR added who are not in Pocket HRMS are left as they are.

Off until HR switches it on (AppSetting "ho_automap"), after looking at the preview. Once on, every employee sync
(scheduled or "Sync now") maps the master straight after.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from daily import employees as emp
from database.models.daily import AppSetting
from database.models.staff import PocketEmployee
from workforce.routing_suggest import HO_CATEGORIES, _api_facts, _blank_hod

KEY = "ho_automap"
SOURCE = "POCKET"
ACTOR = "Pocket HRMS"
API_FIELDS = ("name", "department", "date_of_joining", "hod_name", "reporting_manager")
LABEL = {"name": "Name", "department": "Department", "date_of_joining": "Date of joining", "hod_name": "HOD",
         "reporting_manager": "Reporting manager"}
SHOW = 300          # rows of each kind in the preview
_IST = timezone(timedelta(hours=5, minutes=30))


def _norm(v) -> str:
    if isinstance(v, date):
        return v.isoformat()
    return re.sub(r"\s+", " ", str(v or "").replace("\xa0", " ")).strip().casefold()


def _today() -> date:
    return datetime.now(_IST).date()


# ------------------------------------------------------------------ the switch
def get_config(s: Session) -> dict:
    row = s.get(AppSetting, KEY)
    return {"on": False, "updated_by": None, "last_run": None, **(json.loads(row.value) if row else {})}


def _put(s: Session, cfg: dict, actor: str) -> None:
    row = s.get(AppSetting, KEY) or AppSetting(key=KEY)
    row.value, row.updated_by = json.dumps(cfg, default=str), actor
    s.add(row)
    s.flush()


def is_on(s: Session) -> bool:
    return bool(get_config(s)["on"])


def set_on(s: Session, on: bool, actor: str) -> dict:
    cfg = {**get_config(s), "on": bool(on), "updated_by": actor}
    _put(s, cfg, actor)
    return cfg


# ------------------------------------------------------------------ what Pocket HRMS says
def categories(s: Session) -> set[str]:
    from daily.apimode import get_config as api_mode_config

    return {c.casefold() for c in api_mode_config(s)["categories"]} or set(HO_CATEGORIES)


def api_view(s: Session) -> dict[str, dict]:
    """Per Pocket HRMS employee of the Module 1 categories: the API_FIELDS values, active or not, and an exit date."""
    cats = categories(s)
    facts = _api_facts(s)
    out: dict[str, dict] = {}
    for p in s.scalars(select(PocketEmployee)):
        if (p.category or "").strip().casefold() not in cats:
            continue
        code = emp.norm_code(p.code)
        active = bool(p.is_active) and p.missing_since is None
        out[code] = {"values": {"name": p.name, "department": p.department, "date_of_joining": p.date_of_joining,
                                "hod_name": _blank_hod(p.hod_name),
                                "reporting_manager": (facts.get(code) or {}).get("manager_name")},
                     "active": active, "exit_date": p.last_working_date or p.resignation_date or p.missing_since}
    return out


def locked_fields(s: Session, view: dict[str, dict] | None = None) -> dict[str, list[str]]:
    """While mapping is on: per employee code, the fields Pocket HRMS fills (read-only in the Routing master), plus
    "status". Empty when mapping is off."""
    if not is_on(s):
        return {}
    view = api_view(s) if view is None else view
    return {code: [f for f in API_FIELDS if _norm(v["values"][f])] + ["status"] for code, v in view.items()}


def check_edit(s: Session, code: str, data: dict) -> dict:
    """An HR edit while mapping is on: a field Pocket HRMS fills may be sent unchanged (the editor sends the whole form)
    but not changed. Returns the data without those fields; raises EmployeeError for a change."""
    locked = locked_fields(s).get(emp.norm_code(code), [])
    if not locked:
        return data
    e = emp.get(s, code)
    for f in locked:
        if f in data and f != "status" and _norm(data[f]) != _norm(getattr(e, f)):
            raise emp.EmployeeError(f"{LABEL[f]} comes from Pocket HRMS. Change it there; the next sync brings it here.")
    return {k: v for k, v in data.items() if k not in locked}


# ------------------------------------------------------------------ the plan and its application
def plan(s: Session) -> dict:
    view = api_view(s)
    master = {e.code: e for e in emp.list_all(s)}
    add, update, left, restore = [], [], [], []
    for code, v in sorted(view.items()):
        e = master.get(code)
        vals = v["values"]
        if e is None:
            if v["active"]:
                add.append({"code": code, **{f: vals[f] for f in API_FIELDS}})
            continue
        for f in API_FIELDS:
            if _norm(vals[f]) and _norm(vals[f]) != _norm(getattr(e, f)):
                update.append({"code": code, "name": e.name, "field": f, "label": LABEL[f], "current": getattr(e, f),
                               "api": vals[f]})
        if not v["active"] and e.status == emp.ACTIVE:
            left.append({"code": code, "name": e.name, "exit_date": v["exit_date"] or _today()})
        elif v["active"] and e.status == emp.LEFT:
            restore.append({"code": code, "name": e.name})
    not_in_pocket = sum(1 for c, e in master.items() if c not in view and e.status == emp.ACTIVE)
    return {"add": add, "update": update, "left": left, "restore": restore, "not_in_pocket": not_in_pocket,
            "pocket_people": len(view), "categories": sorted(categories(s))}


def preview(s: Session) -> dict:
    p = plan(s)
    counts = {k: len(p[k]) for k in ("add", "update", "left", "restore")}
    fields: dict[str, int] = {}
    for u in p["update"]:
        fields[u["label"]] = fields.get(u["label"], 0) + 1
    return {"config": get_config(s), "counts": counts, "fields": fields, "not_in_pocket": p["not_in_pocket"],
            "pocket_people": p["pocket_people"], "categories": p["categories"],
            **{k: [{f: _show(v) for f, v in r.items()} for r in p[k][:SHOW]] for k in ("add", "update", "left", "restore")}}


def _show(v):
    return v.isoformat() if isinstance(v, date) else ("" if v is None else v)


def apply(s: Session, actor: str = ACTOR) -> dict:
    """Bring the routing master in line with Pocket HRMS. Every change goes through daily.employees (validated, in each
    employee's history). One failing person never stops the rest."""
    if s.scalar(select(PocketEmployee.id).limit(1)) is None:
        return {"status": "SKIPPED", "reason": "No Pocket HRMS employees synced yet.", "added": 0, "updated": 0,
                "left": 0, "restored": 0, "failed": []}
    p = plan(s)
    failed: list[dict] = []
    done = {"added": 0, "updated": 0, "left": 0, "restored": 0}

    def guard(code: str, work) -> bool:
        try:
            with s.begin_nested():
                work()
            return True
        except (emp.EmployeeError, LookupError, ValueError) as exc:
            failed.append({"code": code, "error": str(exc)})
            return False

    for r in p["add"]:
        def create(r=r):
            emp.create(s, {k: r[k] for k in ("code", *API_FIELDS)}, actor).source = SOURCE
        done["added"] += guard(r["code"], create)
    by_code: dict[str, dict] = {}
    for u in p["update"]:
        by_code.setdefault(u["code"], {})[u["field"]] = u["api"]
    for code, data in by_code.items():
        done["updated"] += guard(code, lambda code=code, data=data: emp.update(s, code, _keep_hod_email(s, code, data), actor))
    for r in p["left"]:
        done["left"] += guard(r["code"], lambda r=r: emp.mark_left(s, r["code"], r["exit_date"], actor))
    for r in p["restore"]:
        done["restored"] += guard(r["code"], lambda r=r: emp.restore(s, r["code"], actor))
    view_codes = set(api_view(s))
    for e in emp.list_all(s):
        if e.code in view_codes and e.source != SOURCE:
            e.source = SOURCE
    cfg = get_config(s)
    cfg["last_run"] = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "actor": actor, **done,
                       "failed": len(failed)}
    _put(s, cfg, actor)
    return {"status": "SUCCESS" if not failed else "PARTIAL", **done, "failed": failed[:50]}


def _keep_hod_email(s: Session, code: str, data: dict) -> dict:
    """Pocket HRMS often spells a HOD differently ("Vipul" for "Vipul Kumar"). A new HOD name whose email HR's HOD list
    does not know keeps the employee's HOD email, so the report still reaches someone; a known name brings its own."""
    if "hod_name" not in data or "hod_email" in data:
        return data
    e = emp.get(s, code)
    if not e.hod_email:
        return data
    try:
        known = emp.hod_email_for(s, data["hod_name"]) if data["hod_name"] else None
    except emp.EmployeeError:
        known = None                    # two HODs share the new name: keep the email HR set
    return {**data, "hod_email": known or e.hod_email}


def run_if_on(s: Session, actor: str = ACTOR) -> str:
    """After an employee sync: map when switched on. Returns a status word for the sync's output."""
    if not is_on(s):
        return "off"
    return apply(s, actor)["status"]
