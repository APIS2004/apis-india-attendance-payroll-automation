"""Phase P12 synchronisation (vendor catalogue "Pocket HRMS API" v1.4): reporting lines from the employee master, the
official category / dropdown lists, and the latest processed salary (Module 4 groundwork).

Same rules as the other Pocket HRMS syncs: every run is logged in pocket_sync_run, a failed call changes nothing, and
nothing is ever written back to Pocket HRMS. Salary amounts are never logged.
"""

from __future__ import annotations

import logging
import os
import re
import time
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.timeutils import now_utc, today_ist
from database.models.staff import PocketEmployee, PocketLookup, PocketReportingLine, PocketSalary
from integrations.pockethrms.client import PocketHRMSClient
from ingestion.landing import land_sync
from integrations.pockethrms.daysync import _failed, _finish, _start
from integrations.pockethrms.errors import PocketHRMSError, PocketHRMSInvalidResponseError
from integrations.pockethrms.sync import SyncOutcome

log = logging.getLogger("integrations.pockethrms.mastersync")

RM_FIELD_ENV = "POCKET_HRMS_REPORTING_MANAGER_FIELD"
DEFAULT_RM_FIELD = "POCKETREPORTINGMANAGER"          # the catalogue's field name for the reporting manager
SALARY_PAUSE_SECONDS = 0.2                           # one call per employee: keep a gentle pace


def rm_field() -> str:
    v = (os.environ.get(RM_FIELD_ENV) or DEFAULT_RM_FIELD).strip()
    return v if re.fullmatch(r"[A-Za-z0-9_]{1,60}", v) else DEFAULT_RM_FIELD


def _value(row: dict, field: str):
    low = {str(k).lower(): v for k, v in row.items()}
    for k in (f"{field}string".lower(), field.lower()):     # dropdowns come back as <FIELD>String (catalogue v1.4)
        v = low.get(k)
        if v not in (None, "", "-") and str(v).strip():
            return str(v).strip()
    return None


def sync_reporting_lines(session: Session, actor: str, *, client: PocketHRMSClient | None = None) -> SyncOutcome:
    client = client or PocketHRMSClient()
    field = rm_field()
    run = _start(session, "REPORTING_LINES", actor)
    try:
        rows = client.employees.fetch_fields_sp(("CODE", field))
    except (PocketHRMSError, ValueError) as exc:
        return _failed(session, run, exc)
    land_sync(session, "REPORTING_LINES", actor, (((_value(r, "CODE") or "").upper(), r) for r in rows), run.id)
    names = {c: n for c, n in session.execute(select(PocketEmployee.code, PocketEmployee.name))}
    existing = {r.employee_code: r for r in session.scalars(select(PocketReportingLine))}
    ts = now_utc()
    inserted = updated = unchanged = skipped = 0
    seen: set[str] = set()
    for row in rows:
        code = (_value(row, "CODE") or "").upper()
        if not code or code in seen:
            skipped += 1
            continue
        seen.add(code)
        raw = _value(row, field)
        m_code = raw.upper() if raw and raw.upper() in names else None
        m = re.fullmatch(r"(.+?)\s*[\(\[]\s*([A-Za-z0-9_-]+)\s*[\)\]]", raw or "")          # "Name (CODE)"
        if m_code is None and m and m.group(2).upper() in names:
            m_code = m.group(2).upper()
        m_name = names.get(m_code) if m_code else raw
        cur = existing.get(code)
        if cur is None:
            session.add(PocketReportingLine(employee_code=code, manager_raw=raw, manager_code=m_code, manager_name=m_name, synced_at=ts))
            inserted += 1
        elif (cur.manager_raw, cur.manager_code, cur.manager_name) != (raw, m_code, m_name):
            cur.manager_raw, cur.manager_code, cur.manager_name, cur.synced_at = raw, m_code, m_name, ts
            updated += 1
        else:
            unchanged += 1
    with_manager = sum(1 for r in rows if _value(r, field))
    return _finish(session, run, fetched=len(rows), inserted=inserted, updated=updated, unchanged=unchanged, partial=skipped,
                   details={"field": field, "with_manager": with_manager})


def sync_lookups(session: Session, actor: str, *, client: PocketHRMSClient | None = None) -> SyncOutcome:
    client = client or PocketHRMSClient()
    run = _start(session, "LOOKUPS", actor)
    try:
        items = client.lookups.fetch()
    except (PocketHRMSError, ValueError) as exc:
        return _failed(session, run, exc)
    if not items:
        return _failed(session, run, PocketHRMSInvalidResponseError("Lookup APIs returned no values; nothing changed."))
    land_sync(session, "LOOKUPS", actor, ((f"{f}|{n}", {"field": f, "item_id": i, "name": n}) for f, i, n in items), run.id)
    existing = {(r.field, r.name.casefold()): r for r in session.scalars(select(PocketLookup))}
    ts, today = now_utc(), today_ist()
    inserted = updated = unchanged = 0
    seen = set()
    for field, item_id, name in items:
        key = (field, name.casefold())
        if key in seen:
            continue
        seen.add(key)
        cur = existing.get(key)
        if cur is None:
            session.add(PocketLookup(field=field, item_id=item_id or None, name=name, synced_at=ts))
            inserted += 1
        elif (cur.item_id, cur.missing_since) != (item_id or None, None):
            cur.item_id, cur.missing_since, cur.synced_at = item_id or None, None, ts
            updated += 1
        else:
            unchanged += 1
    missing = 0
    for key, r in existing.items():
        if key not in seen and r.missing_since is None:
            r.missing_since = today
            missing += 1
    fields = sorted({f for f, _, _ in items})
    return _finish(session, run, fetched=len(items), inserted=inserted, updated=updated, unchanged=unchanged,
                   details={"fields": fields, "no_longer_returned": missing})


def lookup_values(session: Session, field: str) -> set[str]:
    return {n.casefold() for (n,) in session.execute(select(PocketLookup.name).where(PocketLookup.field == field.upper(),
                                                                                       PocketLookup.missing_since.is_(None)))}


def refresh_salaries(session: Session, actor: str, codes: list[str] | None = None, *, client: PocketHRMSClient | None = None,
                     pause: float = SALARY_PAUSE_SECONDS, today: date | None = None) -> SyncOutcome:
    """Fetch the latest processed salary for the given codes (default: every active employee). One call per employee;
    an employee whose call fails is counted and skipped, the rest continue. Amounts are never logged."""
    client = client or PocketHRMSClient()
    month = (today or today_ist()).strftime("%Y-%m")
    if codes is None:
        codes = list(session.scalars(select(PocketEmployee.code).where(PocketEmployee.is_active.is_(True),
                                                                        PocketEmployee.missing_since.is_(None))
                                     .order_by(PocketEmployee.code)))
    run = _start(session, "SALARY", actor)
    existing = {r.employee_code: r for r in session.scalars(select(PocketSalary).where(PocketSalary.fetch_month == month,
                                                                                        PocketSalary.employee_code.in_(codes)))}
    inserted = updated = failed = none = 0
    landed: list[tuple[str, dict]] = []
    first_error: PocketHRMSError | None = None
    for i, code in enumerate(codes):
        try:
            fig = client.salary.fetch(code)
        except PocketHRMSError as exc:
            failed += 1
            first_error = first_error or exc
            if exc.kind in ("AUTH_FAILED", "FORBIDDEN"):
                break                                    # a rejected key will not work for the next person either
            continue
        none += fig is None
        vals = fig or {"net_pay": None, "gross": None, "total_deductions": None}
        landed.append((f"{code}|{month}", {"code": code, "month": month, **vals}))
        cur = existing.get(code)
        if cur is None:
            session.add(PocketSalary(employee_code=code, fetch_month=month, has_payroll=fig is not None, fetched_by=actor, **vals))
            inserted += 1
        else:
            cur.net_pay, cur.gross, cur.total_deductions = vals["net_pay"], vals["gross"], vals["total_deductions"]
            cur.has_payroll, cur.fetched_at, cur.fetched_by = fig is not None, now_utc(), actor
            updated += 1
        if pause and i + 1 < len(codes):
            time.sleep(pause)
    if failed and not (inserted or updated) and first_error is not None:
        return _failed(session, run, first_error)
    land_sync(session, "SALARY", actor, landed, run.id, detail={"month": month, "failed": failed, "filtered": True})
    log.info("pockethrms salary refresh", extra={"employees": len(codes), "failed": failed})
    return _finish(session, run, fetched=len(codes), inserted=inserted, updated=updated, unchanged=0, partial=failed,
                   details={"month": month, "no_processed_payroll": none, "failed": failed})


def lookup_gaps(session: Session) -> list[dict]:
    """Department / category values used locally (Module 1 routing master, Module 2 staff list) that are not on Pocket
    HRMS's official lists. Reported only; nothing is renamed. Empty until the lists are synchronised."""
    from database.models.daily import Employee as RoutingEmployee

    out: list[dict] = []
    for field, column, source in (("DEPARTMENT", RoutingEmployee.department, "Module 1 routing master"),):
        official = lookup_values(session, field)
        if not official:
            continue
        used: dict[str, int] = {}
        for (v,) in session.execute(select(column)):
            if v and v.strip():
                used[v.strip()] = used.get(v.strip(), 0) + 1
        for v, n in sorted(used.items()):
            if v.casefold() not in official:
                out.append({"field": field, "value": v, "employees": n, "source": source,
                            "detail": f"{field.title()} \"{v}\" ({n} employee(s)) is not on Pocket HRMS's {field.lower()} list"})
    cat_official = lookup_values(session, "CATEGORY")
    if cat_official:
        used: dict[str, int] = {}
        for (v,) in session.execute(select(PocketEmployee.category)):
            if v and v.strip():
                used[v.strip()] = used.get(v.strip(), 0) + 1
        for v, n in sorted(used.items()):
            if v.casefold() not in cat_official:
                out.append({"field": "CATEGORY", "value": v, "employees": n, "source": "Pocket HRMS employee master",
                            "detail": f"Category \"{v}\" ({n} employee(s)) is not on Pocket HRMS's category list"})
    return out
