"""/api/v2 (blueprint 12): the same data as v1 with the platform's guarantees.

- lists are keyset-paged (`after` = the last key seen; `next` in the answer), never OFFSET;
- a single record carries `ETag: "<row_version>"`; a change needs `If-Match` with it (412 when someone else changed
  the record first, 428 when the header is missing), so two HR users never overwrite each other;
- every audited table has its row history (audit.row_change);
- the Command Centre summary is served from the versioned cache (never stale: keyed on the data versions).
v1 stays unchanged for the current screens.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from api.deps import get_db, require
from api.routers.employees import EmployeeIn
from daily import employees as emp
from database.models.daily import Employee
from database.models.platform import RowChange
from dataplatform.hooks import AUDITED_TABLES
from security.audit import record_activity
from security.permissions import Perm, Principal

router = APIRouter(tags=["v2"])


def _employee(e: Employee) -> dict:
    return {**emp.to_dict(e), "row_version": e.row_version}


def _etag(e: Employee) -> str:
    return f'"{e.row_version}"'


@router.get("/employees")
def employees(after: str = "", limit: int = Query(100, ge=1, le=500), q: str = Query("", max_length=100),
              status_: str = Query("", alias="status", pattern="^(|ACTIVE|LEFT)$"),
              _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    stmt = select(Employee).order_by(Employee.code).limit(limit + 1)
    if after:
        stmt = stmt.where(Employee.code > emp.norm_code(after))
    if status_:
        stmt = stmt.where(Employee.status == status_)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Employee.code.ilike(like), Employee.name.ilike(like), Employee.department.ilike(like)))
    rows = list(db.scalars(stmt))
    more = len(rows) > limit
    rows = rows[:limit]
    return {"items": [_employee(e) for e in rows], "next": rows[-1].code if more and rows else None}


@router.get("/employees/{code}")
def employee(code: str, response: Response, _: Principal = Depends(require(Perm.VIEW_INSIGHTS)),
             db: Session = Depends(get_db)) -> dict:
    try:
        e = emp.get(db, code)
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc).strip("'\"")) from None
    response.headers["ETag"] = _etag(e)
    return _employee(e)


@router.patch("/employees/{code}")
def patch_employee(code: str, body: EmployeeIn, response: Response,
                   if_match: str | None = Header(None, alias="If-Match"),
                   principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)), db: Session = Depends(get_db)) -> dict:
    if not if_match:
        raise HTTPException(status.HTTP_428_PRECONDITION_REQUIRED, "Send If-Match with the record's ETag.")
    try:
        e = emp.get(db, code)
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc).strip("'\"")) from None
    if if_match.strip().removeprefix("W/").strip('"') != str(e.row_version):
        raise HTTPException(status.HTTP_412_PRECONDITION_FAILED,
                            "Someone else changed this employee since you opened it. Reload and try again.")
    data = body.model_dump(exclude_unset=True)
    data.pop("code", None)
    try:
        e = emp.update(db, code, data, principal.username)
        db.flush()
    except emp.EmployeeError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc).strip("'\"")) from None
    except StaleDataError:                        # changed between our read and our write (version_id_col)
        raise HTTPException(status.HTTP_412_PRECONDITION_FAILED,
                            "Someone else changed this employee since you opened it. Reload and try again.") from None
    record_activity(db, "EMPLOYEE_UPDATE", "SUCCESS", username=principal.username, detail={"code": e.code, "api": "v2"})
    response.headers["ETag"] = _etag(e)
    return _employee(e)


@router.get("/history/{table}/{key}")
def history(table: str, key: str, before: int | None = Query(None, ge=1), limit: int = Query(50, ge=1, le=500),
            _: Principal = Depends(require(Perm.MANAGE_SETTINGS)), db: Session = Depends(get_db)) -> dict:
    """Row history of one record of an audited table; `key` is its primary key (for employee: the numeric id)."""
    if table not in AUDITED_TABLES:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No history is kept for that table.")
    stmt = (select(RowChange).where(RowChange.table_name == table, RowChange.row_key == key)
            .order_by(RowChange.id.desc()).limit(limit))
    if before:
        stmt = stmt.where(RowChange.id < before)
    rows = list(db.scalars(stmt))
    return {"items": [{"id": r.id, "occurred_at": r.occurred_at, "action": r.action, "old": r.old, "new": r.new,
                       "actor": r.actor, "batch_id": r.batch_id} for r in rows],
            "next_before": rows[-1].id if len(rows) == limit else None}


@router.get("/command-centre")
def command_centre(response: Response, day: date | None = Query(None, alias="date"),
                   sales_day: date | None = Query(None, alias="sales_date"),
                   _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    """The v1 Command Centre answer from the versioned cache. The key holds the IST minute, because the answer
    also says how long ago each sync ran."""
    from command_centre import service as cc
    from core.timeutils import now_ist
    from dataplatform.versions import cached
    from integrations.pockethrms.auth import AuthenticationManager

    configured = AuthenticationManager().is_configured
    key = f"v2:cc:{day}:{sales_day}:{configured}:{now_ist():%Y-%m-%dT%H:%M}"
    value, how = cached(db, key, ("hr", "attendance", "sales", "ref", "ingest"),
                        lambda: cc.summary(db, configured, day, sales_day=sales_day), shared=False)
    response.headers["X-Cache"] = how
    return value
