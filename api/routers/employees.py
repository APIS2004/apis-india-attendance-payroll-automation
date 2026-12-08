"""Employee master: list (filtered on screen), add, edit, mark Left / restore, history, Excel import/export."""

from __future__ import annotations

import io
from datetime import date

import xlsxwriter
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from api.deps import get_db, get_settings, require
from core.config import Settings
from daily import employees as emp
from workforce import ho_automap
from security.audit import record_activity
from security.permissions import Perm, Principal

router = APIRouter(tags=["employees"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class EmployeeIn(BaseModel):
    code: str | None = None
    name: str | None = None
    department: str | None = None
    date_of_joining: str | None = None
    hod_name: str | None = None
    hod_email: str | None = None
    team_lead_email: str | None = None
    also_to: str | None = None
    reporting_manager: str | None = None


class LeftIn(BaseModel):
    exit_date: date


def _bad(exc: Exception, code: int = status.HTTP_422_UNPROCESSABLE_CONTENT) -> HTTPException:
    return HTTPException(code, str(exc).strip("'\""))


@router.get("/employees")
def list_employees(_: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    """`from_api` per employee: the fields Pocket HRMS fills while mapping is on (read-only here); the rest HR edits."""
    locked = ho_automap.locked_fields(db)
    return {"employees": [{**emp.to_dict(e), "from_api": locked.get(e.code, [])} for e in emp.list_all(db)],
            "summary": emp.summary(db), "from_pocket": ho_automap.is_on(db)}


def _from_pocket(db: Session, code: str, what: str) -> None:
    if "status" in ho_automap.locked_fields(db).get(emp.norm_code(code), []):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{what} comes from Pocket HRMS for this employee; the sync keeps it up to date.")


@router.post("/employees", status_code=status.HTTP_201_CREATED)
def create_employee(body: EmployeeIn, principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)),
                    db: Session = Depends(get_db)) -> dict:
    _from_pocket(db, body.code or "", "This employee")
    try:
        e = emp.create(db, body.model_dump(), principal.username)
    except emp.EmployeeError as exc:
        raise _bad(exc) from None
    record_activity(db, "EMPLOYEE_CREATE", "SUCCESS", username=principal.username, detail={"code": e.code})
    return emp.to_dict(e)


@router.put("/employees/{code}")
def update_employee(code: str, body: EmployeeIn, principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)),
                    db: Session = Depends(get_db)) -> dict:
    data = body.model_dump(exclude_unset=True)
    data.pop("code", None)                      # the code identifies the employee and is not editable
    try:
        data = ho_automap.check_edit(db, code, data)
        e = emp.update(db, code, data, principal.username)
    except LookupError as exc:
        raise _bad(exc, status.HTTP_404_NOT_FOUND) from None
    except emp.EmployeeError as exc:
        raise _bad(exc) from None
    record_activity(db, "EMPLOYEE_UPDATE", "SUCCESS", username=principal.username, detail={"code": e.code})
    return emp.to_dict(e)


@router.post("/employees/{code}/left")
def mark_left(code: str, body: LeftIn, principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)),
              db: Session = Depends(get_db)) -> dict:
    _from_pocket(db, code, "Left / active status")
    try:
        e = emp.mark_left(db, code, body.exit_date, principal.username)
    except LookupError as exc:
        raise _bad(exc, status.HTTP_404_NOT_FOUND) from None
    record_activity(db, "EMPLOYEE_LEFT", "SUCCESS", username=principal.username,
                    detail={"code": e.code, "exit_date": body.exit_date.isoformat()})
    return emp.to_dict(e)


@router.post("/employees/{code}/restore")
def restore(code: str, principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)), db: Session = Depends(get_db)) -> dict:
    _from_pocket(db, code, "Left / active status")
    try:
        e = emp.restore(db, code, principal.username)
    except LookupError as exc:
        raise _bad(exc, status.HTTP_404_NOT_FOUND) from None
    record_activity(db, "EMPLOYEE_RESTORE", "SUCCESS", username=principal.username, detail={"code": e.code})
    return emp.to_dict(e)


@router.get("/employees/{code}/history")
def history(code: str, _: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> list[dict]:
    return emp.history(db, code)


@router.post("/employees/import")
async def import_file(file: UploadFile = File(...), principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)),
                      settings: Settings = Depends(get_settings), db: Session = Depends(get_db)) -> dict:
    if ho_automap.is_on(db):
        raise HTTPException(status.HTTP_409_CONFLICT, "Employees come from Pocket HRMS now; the Excel import is switched off. "
                                                      "Fill what Pocket HRMS leaves empty with Edit.")
    limit = settings.uploads.max_file_size_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"File is larger than {settings.uploads.max_file_size_mb} MB.")
    try:
        rows = emp.read_master_file(file.filename or "employees.xlsx", data)
    except emp.EmployeeError as exc:
        raise _bad(exc) from None
    result = emp.import_rows(db, rows, principal.username)
    out = result.as_dict()
    try:
        extras = emp.read_routing_extras(file.filename or "employees.xlsx", data)
    except emp.EmployeeError:
        extras = {}
    if extras:
        from daily import routing

        out["routing"] = routing.apply_workbook(db, settings, extras, principal.username)
    record_activity(db, "EMPLOYEE_IMPORT", "SUCCESS", username=principal.username,
                    detail={k: v for k, v in out.items() if k not in ("problems", "routing")})
    return out


@router.get("/employees/export")
def export(_: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> Response:
    """Same columns as HR's import file (plus Status / Last working day), so it can be edited and re-imported."""
    head = ["EMPLOYEE CODE", "Employee Name", "Department", "DOJ", "HOD", "Email ID - HOD", "Sub split ID", "Also send to",
            "Reporting Manager", "Team", "Status", "Last working day"]
    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False})
    ws = wb.add_worksheet("Employees")
    bold = wb.add_format({"bold": True, "bg_color": "#835415", "font_color": "#FFFFFF"})
    for j, h in enumerate(head):
        ws.write(0, j, h, bold)
    for i, e in enumerate(emp.list_all(db), start=1):
        d = emp.to_dict(e)
        vals = [d["code"], d["name"], d["department"], d["date_of_joining"] or "", d["hod_name"], d["hod_email"],
                d["team_lead_email"], d["also_to"], d["reporting_manager"], d["team"], "Left" if d["status"] == emp.LEFT else "Active",
                d["exit_date"] or ""]
        for j, v in enumerate(vals):
            ws.write_string(i, j, str(v))
    ws.set_column(0, 0, 14)
    ws.set_column(1, 10, 22)
    ws.freeze_panes(1, 2)
    wb.close()
    return Response(buf.getvalue(), media_type=XLSX,
                    headers={"Content-Disposition": f'attachment; filename="APIS_Employees_{date.today():%Y-%m-%d}.xlsx"'})


# ---------------------------------------------------------------- routing from the API (suggestions HR applies)
class ApplyIn(BaseModel):
    ids: list[str]


@router.get("/routing/suggestions")
def routing_suggestions(_: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    """What Pocket HRMS says about each person's manager, manager email and HOD, next to the routing masters.
    Nothing is changed here."""
    from workforce.routing_suggest import suggestions
    return suggestions(db)


@router.post("/routing/suggestions/apply")
def apply_routing_suggestions(body: ApplyIn, principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)),
                              db: Session = Depends(get_db)) -> dict:
    """Apply the suggestions HR picked (by id), through the masters' own validation; each change is in the history."""
    from workforce.routing_suggest import apply
    if not body.ids:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Pick at least one suggestion.")
    out = apply(db, body.ids[:2000], principal.username)
    record_activity(db, "ROUTING_FROM_API", "SUCCESS" if not out["failed"] else "FAILED", username=principal.username,
                    detail={"applied": len(out["applied"]), "failed": len(out["failed"]),
                            "fields": sorted({i.split(":")[-1] for i in out["applied"]})})
    return out


# ---------------------------------------------------------------- employees from Pocket HRMS (automatic mapping)
class FromPocketIn(BaseModel):
    on: bool


@router.get("/routing/from-pocket")
def from_pocket_preview(_: Principal = Depends(require(Perm.VIEW_INSIGHTS)), db: Session = Depends(get_db)) -> dict:
    """The switch, and what mapping would change now: people to add, fields to update, leavers, returners."""
    return ho_automap.preview(db)


@router.put("/routing/from-pocket")
def from_pocket_switch(body: FromPocketIn, principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)),
                       db: Session = Depends(get_db)) -> dict:
    """Switch automatic mapping on (maps at once, then after every employee sync) or off (the master stays as it is)."""
    ho_automap.set_on(db, body.on, principal.username)
    result = ho_automap.apply(db, principal.username) if body.on else None
    record_activity(db, "ROUTING_FROM_POCKET", "SUCCESS", username=principal.username,
                    detail={"on": body.on, **({k: result[k] for k in ("added", "updated", "left", "restored")} if result else {})})
    return {"config": ho_automap.get_config(db), "result": result}


@router.post("/routing/from-pocket/run")
def from_pocket_run(principal: Principal = Depends(require(Perm.MANAGE_EMPLOYEES)), db: Session = Depends(get_db)) -> dict:
    """Map now, from the employees last synced from Pocket HRMS."""
    if not ho_automap.is_on(db):
        raise HTTPException(status.HTTP_409_CONFLICT, "Switch on mapping from Pocket HRMS first.")
    result = ho_automap.apply(db, principal.username)
    record_activity(db, "ROUTING_FROM_POCKET", result["status"], username=principal.username,
                    detail={k: result[k] for k in ("added", "updated", "left", "restored")})
    return result
